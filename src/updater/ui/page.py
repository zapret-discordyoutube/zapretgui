# updater/ui/page.py
"""Страница мониторинга серверов обновлений"""

import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QHBoxLayout,
)

from ui.pages.base_page import BasePage
from ui.fluent_widgets import SettingsCard
from ui.theme import get_theme_tokens
from app.ui_texts import tr as tr_catalog
from log.log import log
from updater.page_actions import (
    AutoCheckSetting,
    ChannelOpener,
    ShareInternetSetting,
    ShareLanSetting,
    run_update_setting_write,
)
from updater.server_status_table_state import ServerStatusTableState
from updater.ui.main_build import (
    build_servers_header_widgets,
    build_servers_table_widget,
)
from updater.ui.language import apply_servers_page_language
from updater.ui.table_view import (
    recolor_active_server_rows,
    refresh_server_rows,
    reset_server_rows as reset_servers_table_rows,
    upsert_server_status as upsert_server_table_status,
)
from updater.ui.settings_build import (
    build_servers_settings_section,
    build_servers_telegram_section,
)
from core.background.latest_value_worker_state import LatestValueWorkerState
from core.background.one_shot_worker_runtime import OneShotWorkerRuntime
from ui.widgets.win11_controls import Win11ToggleRow
from qfluentwidgets import (
    CaptionLabel, FluentIcon, PushSettingCard, SettingCardGroup, InfoBar,
)

from config.build_info import APP_VERSION, CHANNEL

from updater.ui.update_card import UpdateStatusCard
from updater.ui.update_dialog import UpdateDialog
from updater.ui.update_flow import UpdateFlow, UpdateOffer
from utils.hidden_errors import hidden_error



# Окно обновления ложится поверх окна программы. Пока оно скрыто в трее или
# свёрнуто, окно обновления ждёт: иначе всплыло бы само по себе, без хозяина.
_DIALOG_WAIT_INTERVAL_MS = 1000
_DIALOG_WAIT_MAX_TICKS = 20 * 60

# Проверки, которые программа запускает сама: при запуске и дальше в фоне.
_AUTOMATIC_CHECK_SOURCES = frozenset({"startup", "background"})


class ServersPage(BasePage):
    """Страница «Серверы»: статус обновления, таблица источников, установка.

    Страница только показывает. Проверкой владеет ``UpdateCheckService``,
    установкой — ``UpdateInstallService``, общий итог проверки — координатор
    ``UpdaterFeature``: его видят и страница, и проверка при запуске.

    Обновление программа ставит сама, без окна с вопросом, когда это
    разрешил сервер, ведущий очередь на скачивание (``auto_install`` в итоге
    проверки). Пока очередь не дошла (``awaiting_signal``), находка тихо ждёт
    на карточке. Во всех остальных случаях она показывается одним окном
    ``UpdateDialog``. Его
    состояние (и ход загрузки) хранит ``UpdateFlow``: окно можно скрыть и
    открыть снова кнопкой на карточке.
    """

    def __init__(
        self,
        parent=None,
        *,
        updater_feature,
        check_service,
        install_service,
        open_about,
        create_changelog_link_open_worker,
        open_activity=None,
    ):
        super().__init__(
            "Серверы",
            "Мониторинг серверов обновлений",
            parent,
            title_key="page.servers.title",
            subtitle_key="page.servers.subtitle",
        )

        self._tokens = get_theme_tokens()
        self._server_table_state = ServerStatusTableState()
        self._updater_feature = updater_feature
        self._check_service = check_service
        self._install_service = install_service
        self._auto_check = AutoCheckSetting(updater_feature=updater_feature, parent=self)
        self._share_lan = ShareLanSetting(updater_feature=updater_feature, parent=self)
        self._share_internet = ShareInternetSetting(updater_feature=updater_feature, parent=self)
        self._channel_opener = ChannelOpener(updater_feature=updater_feature, parent=self)
        self._create_changelog_link_open_worker = create_changelog_link_open_worker
        self._open_about = open_about
        self._open_activity = open_activity
        self._idle_view_applied = False
        self._cleanup_in_progress = False
        self._auto_check_enabled = False
        self._share_lan_enabled = True
        self._share_internet_enabled = False
        self._found_version = ""
        self._found_source = ""
        self._flow = UpdateFlow(language=self._ui_language, parent=self)
        self._update_dialog: UpdateDialog | None = None
        # Номер итога проверки, на который страница уже ответила сама:
        # установкой или окном.
        self._auto_opened_revision = 0
        # Версия, которую пользователь отложил или пропустил в окне: до
        # перезапуска программа её сама не ставит и окном не предлагает.
        self._declined_version = ""
        # Версия, для которой окно уже открывалось по фоновой проверке:
        # она повторяется каждые полчаса, а окно — нет.
        self._background_offered_version = ""
        # Таймер принадлежит странице и умирает вместе с ней.
        self._dialog_wait_timer = QTimer(self)
        self._dialog_wait_timer.setInterval(_DIALOG_WAIT_INTERVAL_MS)
        self._dialog_wait_timer.timeout.connect(self._retry_present_update_dialog)
        self._dialog_wait_ticks = 0
        self._changelog_link_open_runtime = OneShotWorkerRuntime()
        self._changelog_link_open_runtime_worker = None
        self._changelog_link_open_state = LatestValueWorkerState(
            self._changelog_link_open_runtime,
            empty_value=None,
        )

        self._build_ui()
        self._apply_page_theme(force=True)
        self._connect_services()
        self._unsubscribe_check = self._updater_feature.subscribe_update_check(
            self._apply_check_snapshot,
            emit_initial=True,
        )
        self._auto_check.load()
        self._share_lan.load()
        self._share_internet.load()

    def _tr(self, key: str, default: str) -> str:
        return tr_catalog(key, language=self._ui_language, default=default)

    def _connect_services(self) -> None:
        self._check_service.server_status.connect(self._on_server_status)
        self._install_service.stage_changed.connect(self._flow.on_stage)
        self._install_service.progress.connect(self._flow.on_progress)
        self._install_service.downloaded.connect(self._flow.on_downloaded)
        self._install_service.failed.connect(self._on_install_failed)
        self._flow.changed.connect(self._on_flow_changed)
        self._auto_check.loaded.connect(self._on_auto_check_loaded)
        self._share_lan.loaded.connect(self._on_share_lan_loaded)
        self._share_internet.loaded.connect(self._on_share_internet_loaded)
        self._channel_opener.failed.connect(self.show_update_channel_open_error)

    # ── Проверка ────────────────────────────────────────────────────────

    def _request_check_updates(self) -> None:
        if self._install_service.is_busy:
            return
        if not self._check_service.start(language=self._ui_language):
            return
        # Строки новой проверки приходят очередью Qt уже после этого места.
        self.update_card.set_details_action("")
        self.reset_server_rows()

    def _on_server_status(self, server_name: str, status: dict) -> None:
        if self._cleanup_in_progress:
            return
        upsert_server_table_status(
            self.servers_table,
            table_state=self._server_table_state,
            server_name=server_name,
            status=status,
            channel=CHANNEL,
            language=self._ui_language,
            accent_hex=self._tokens.accent_hex,
        )

    def _apply_check_snapshot(self, snapshot) -> None:
        """Общий итог проверки: и ручной, и при запуске программы."""
        if self._cleanup_in_progress:
            return
        phase = str(getattr(snapshot, "phase", "") or "")
        if self._install_service.is_busy and phase != "completed":
            # Фоновая проверка совпала с идущей установкой: карточка
            # показывает загрузку, а не «Проверка…».
            return
        if phase == "checking":
            self.update_card.start_checking()
            return
        if phase == "skipped":
            self._show_idle_hint(snapshot)
            return
        if phase == "error":
            message = str(getattr(snapshot, "error", "") or "").strip() or self._tr(
                "page.servers.update.error.check_failed",
                "Не удалось проверить обновления",
            )
            self.update_card.set_error(message)
            return
        if phase != "completed":
            return

        version = str(getattr(snapshot, "version", "") or "")
        if not bool(getattr(snapshot, "has_update", False)):
            self._found_version = ""
            self._flow.clear_offer()
            self.update_card.set_details_action("")
            self.update_card.stop_checking(False, version)
            return

        self._found_version = version
        self._found_source = str(getattr(snapshot, "release_source", "") or "")
        history = tuple(getattr(snapshot, "release_history", ()) or ())
        if not history:
            history = (
                {
                    "version": version,
                    "notes": str(getattr(snapshot, "release_notes", "") or ""),
                    "published_at": "",
                    "url": str(getattr(snapshot, "release_url", "") or ""),
                },
            )
        self._flow.set_offer(
            UpdateOffer(
                version=version,
                current_version=APP_VERSION,
                source=self._found_source,
                url=str(getattr(snapshot, "release_url", "") or ""),
                history=history,
            )
        )
        if self._install_service.is_busy:
            return
        if self._found_source:
            self.update_card.show_found_update(version, self._found_source)
        else:
            self.update_card.stop_checking(True, version)
        self.update_card.set_details_action(self._tr("page.servers.update.button.details", "Подробнее"))

        # На каждый итог проверки страница отвечает сама один раз.
        revision = int(getattr(snapshot, "revision", 0) or 0)
        if revision == self._auto_opened_revision:
            return
        self._auto_opened_revision = revision
        source = str(getattr(snapshot, "source", "") or "")
        if source not in _AUTOMATIC_CHECK_SOURCES:
            # Пользователь проверил сам: показываем, что нашлось, и ждём кнопку.
            self.present_update_dialog()
            return
        if bool(getattr(snapshot, "user_skipped", False)) or version == self._declined_version:
            # «Пропустить версию» и «Позже»: программа не навязывает находку.
            return
        if bool(getattr(snapshot, "auto_install", False)) and self._start_install(automatic=True):
            return
        if bool(getattr(snapshot, "awaiting_signal", False)):
            # Версия в очереди на скачивание: программа поставит её сама,
            # когда сервер разрешит. Торопящийся нажмёт «Подробнее».
            return
        # Очереди на сервере нет, попытки автоустановки исчерпаны или
        # установка не началась: предлагаем окном. Фоновая проверка
        # повторяется, поэтому окно на одну версию — одно.
        if source == "background":
            if version == self._background_offered_version:
                return
            self._background_offered_version = version
        self.present_update_dialog()

    def _show_idle_hint(self, snapshot=None) -> None:
        if snapshot is None:
            snapshot = self._updater_feature.current_update_check_snapshot()
        phase = str(getattr(snapshot, "phase", "") or "")
        completed_at = float(getattr(snapshot, "completed_at", 0.0) or 0.0)
        if phase in {"completed", "skipped"} and completed_at > 0:
            self.update_card.show_checked_ago(max(time.time() - completed_at, 0.0))
        elif self._auto_check_enabled:
            self.update_card.show_auto_enabled_hint()
        else:
            self.update_card.show_manual_hint()

    def onboarding_target(self, name: str):
        """Экскурсия показывает карточку обновления с таблицей серверов и выключатель раздачи по сети."""
        if name == "update":
            return [self.__dict__.get("update_card"), self.__dict__.get("servers_table")]
        if name == "share":
            return self.__dict__.get("_share_lan_card")
        if name == "share_internet":
            return self.__dict__.get("_share_internet_card")
        return None

    def check_now(self) -> None:
        """Проверить обновление сейчас (плашка версии в верхней панели окна)."""
        self._request_check_updates()

    def on_page_activated(self) -> None:
        if self._idle_view_applied:
            return
        self._idle_view_applied = True
        snapshot = self._updater_feature.current_update_check_snapshot()
        phase = str(getattr(snapshot, "phase", "") or "")
        if self._found_version or self._install_service.is_busy or phase in {"checking", "error"}:
            return
        self._show_idle_hint(snapshot)

    # ── Установка ───────────────────────────────────────────────────────

    def present_update_dialog(self) -> bool:
        """Открывает окно обновления (или поднимает уже открытое)."""
        if self._cleanup_in_progress or self._flow.offer is None:
            self._dialog_wait_timer.stop()
            return False
        if self._update_dialog is not None:
            self._dialog_wait_timer.stop()
            return True
        host = self.window()
        if host is None or host is self or not host.isVisible() or host.isMinimized():
            # Окно программы в трее, свёрнуто или страница ещё не встала в
            # него: откроем, когда окно покажут.
            if not self._dialog_wait_timer.isActive():
                self._dialog_wait_ticks = 0
                self._dialog_wait_timer.start()
            return False
        self._dialog_wait_timer.stop()
        dialog = UpdateDialog(host, flow=self._flow, language=self._ui_language)
        dialog.install_clicked.connect(self._request_install_update)
        dialog.later_clicked.connect(self._request_dismiss_update)
        dialog.skip_clicked.connect(self._request_skip_update)
        dialog.telegram_clicked.connect(self._open_telegram_channel)
        dialog.link_clicked.connect(self._request_changelog_link_open)
        dialog.finished.connect(self._on_update_dialog_finished)
        self._update_dialog = dialog
        dialog.open()
        return True

    def _retry_present_update_dialog(self) -> None:
        self._dialog_wait_ticks += 1
        if self._dialog_wait_ticks > _DIALOG_WAIT_MAX_TICKS:
            # Долго не открывали: обновление ждёт на карточке «Подробнее».
            self._dialog_wait_timer.stop()
            return
        self.present_update_dialog()

    def _on_update_dialog_finished(self, _code: int = 0) -> None:
        dialog, self._update_dialog = self._update_dialog, None
        if dialog is not None:
            dialog.deleteLater()
        self._on_flow_changed()

    def _request_install_update(self) -> None:
        self._start_install(automatic=False)

    def _host_window_shown(self) -> bool:
        host = self.window()
        return host is not None and host is not self and host.isVisible()

    def _host_window_in_use(self) -> bool:
        """Человек сейчас в окне программы: оно на экране и активно."""
        host = self.window()
        return self._host_window_shown() and not host.isMinimized() and host.isActiveWindow()

    def _start_install(self, *, automatic: bool) -> bool:
        """Начинает скачивание и установку. False — установка не началась.

        ``automatic`` — программа ставит находку сама, без кнопки «Обновить».
        Какое окно при этом показать, зависит от того, где сейчас человек
        (решение владельца, 2026-10-10):

        * он в окне программы — большое окно, как по кнопке «Обновить»:
          программа перезапускается у него на глазах, пусть видит всё;
        * программа в трее, свёрнута или он в другом окне — маленькая
          скруглённая карточка в правом нижнем углу экрана, поверх всех окон
          и без захвата фокуса. Новая версия в этом случае открывается в
          трее (как в Zapret KVN): окно, которым человек сейчас не
          пользуется, не выскакивает поверх его работы.
        """
        offer = self._flow.offer
        if self._cleanup_in_progress or offer is None:
            return False
        if self._check_service.is_busy:
            return False
        in_tray = automatic and not self._host_window_in_use()
        splash = self._build_restart_splash_spec(offer, compact=in_tray)
        if not self._install_service.start(offer.version, splash=splash, start_in_tray=in_tray):
            return False
        # Новая версия покажет «Что нового» из сохранённого текста, без сети.
        history = offer.history
        version = offer.version
        if automatic:
            log(
                f"Обновление v{version} ставится само, без вопроса"
                + (" (программа в трее: новая версия откроется там же)" if in_tray else ""),
                "🔄 UPDATE",
            )
            # Попытка идёт в счёт лимита: он останавливает петлю перезапусков,
            # если установщик раз за разом не справляется.
            run_update_setting_write(
                lambda: self._updater_feature.note_auto_install_attempt(version),
                name="updater-auto-install-attempt",
                description="попытку автообновления",
            )
        run_update_setting_write(
            lambda: self._updater_feature.remember_whats_new(version, history),
            name="updater-whats-new-remember",
            description="текст «Что нового»",
        )
        self._flow.start_download()
        return True

    def _build_restart_splash_spec(self, offer, *, compact: bool = False, take_focus: bool = True):
        """Окно-продолжение встанет на место окна обновления, пока версия меняется."""
        try:
            from updater.ui.restart_splash_spec import build_restart_splash_spec

            dialog = self._update_dialog
            return build_restart_splash_spec(
                self.window(),
                dialog_widget=getattr(dialog, "widget", None),
                current_version=offer.current_version,
                target_version=offer.version,
                language=self._ui_language,
                compact=compact,
                take_focus=take_focus,
            )
        except Exception as exc:
            # Без окна-продолжения обновление всё равно пройдёт.
            log(f"Окно-продолжение не подготовлено: {exc}", "🔄 UPDATE")
            return None

    def _on_install_failed(self, error: str) -> None:
        if self._cleanup_in_progress:
            return
        self._flow.on_failed(error)

    def _on_flow_changed(self) -> None:
        """Карточка статуса повторяет, что происходит с окном обновления."""
        if self._cleanup_in_progress:
            return
        flow = self._flow
        offer = flow.offer
        version = offer.version if offer is not None else ""
        if flow.is_busy:
            progress = flow.progress
            message = progress.stage_text
            if flow.phase == "downloading" and progress.known_size:
                message = f"{int(progress.percent)}%  ·  {progress.size_text}"
            self.update_card.show()
            self.update_card.show_downloading(version, message)
            self.update_card.set_check_enabled(False)
            self.update_card.set_details_action(
                "" if self._update_dialog is not None else self._tr("page.servers.update.button.show", "Показать")
            )
            return
        if flow.phase == "failed":
            self.update_card.show_download_error()
            self.update_card.set_check_enabled(True)
            self.update_card.set_details_action(self._tr("page.servers.update.button.details", "Подробнее"))

    def _request_dismiss_update(self) -> None:
        if not self._found_version:
            return
        log("Обновление отложено пользователем", "🔄 UPDATE")
        self._declined_version = self._found_version
        self.update_card.show_deferred(self._found_version)
        self.update_card.set_details_action(self._tr("page.servers.update.button.details", "Подробнее"))

    def _request_skip_update(self) -> None:
        version = self._found_version
        if not version:
            return
        log(f"Пользователь пропустил версию v{version}: программа её не ставит и не предлагает", "🔄 UPDATE")
        self._declined_version = version
        run_update_setting_write(
            lambda: self._updater_feature.set_update_skipped_version(version),
            name="updater-skip-version",
            description="пропущенную версию",
        )
        self.update_card.show_deferred(version)
        self.update_card.set_details_action(self._tr("page.servers.update.button.details", "Подробнее"))

    # ── Настройки и Telegram ────────────────────────────────────────────

    def _on_auto_check_loaded(self, enabled: bool) -> None:
        if self._cleanup_in_progress or self._auto_check.user_changed:
            return
        self._auto_check_enabled = bool(enabled)
        self._set_auto_check_toggle_checked(bool(enabled))
        if self._idle_view_applied and not self._found_version:
            snapshot = self._updater_feature.current_update_check_snapshot()
            if str(getattr(snapshot, "phase", "") or "") not in {"checking", "error"}:
                self._show_idle_hint(snapshot)

    def _on_auto_check_toggled(self, enabled: bool):
        self._auto_check_enabled = bool(enabled)
        self._auto_check.save(bool(enabled))
        if enabled:
            self.update_card.show_auto_enabled_hint()
        else:
            self.update_card.show_manual_hint()
        log(f"Автообновление: {'включено' if enabled else 'отключено'}", "🔄 UPDATE")

    def _on_share_lan_loaded(self, enabled: bool) -> None:
        if self._cleanup_in_progress or self._share_lan.user_changed:
            return
        self._share_lan_enabled = bool(enabled)
        card = getattr(self, "_share_lan_card", None)
        if card is not None:
            card.setChecked(bool(enabled), block_signals=True)

    def _on_share_lan_toggled(self, enabled: bool) -> None:
        self._share_lan_enabled = bool(enabled)
        self._share_lan.save(bool(enabled))
        log(f"Раздача обновлений по сети: {'включена' if enabled else 'выключена'}", "🔄 UPDATE")

    def _on_share_internet_loaded(self, enabled: bool) -> None:
        if self._cleanup_in_progress or self._share_internet.user_changed:
            return
        self._share_internet_enabled = bool(enabled)
        card = getattr(self, "_share_internet_card", None)
        if card is not None:
            card.setChecked(bool(enabled), block_signals=True)

    def _on_share_internet_toggled(self, enabled: bool) -> None:
        self._share_internet_enabled = bool(enabled)
        self._share_internet.save(bool(enabled))
        log(f"Раздача обновлений через интернет: {'включена' if enabled else 'выключена'}", "🔄 UPDATE")

    def _set_auto_check_toggle_checked(self, enabled: bool) -> None:
        toggle = getattr(self, "auto_check_toggle", None)
        if toggle is None:
            return
        try:
            toggle.setChecked(bool(enabled), block_signals=True)
        except TypeError:
            previous = toggle.blockSignals(True)
            try:
                toggle.setChecked(bool(enabled))
            finally:
                toggle.blockSignals(previous)

    def _open_telegram_channel(self):
        self._channel_opener.open(CHANNEL)

    def show_update_channel_open_error(self, error: str) -> None:
        InfoBar.warning(
            title=self._tr("page.servers.telegram.error.title", "Ошибка"),
            content=self._tr(
                "page.servers.telegram.error.open_channel",
                "Не удалось открыть Telegram канал:\n{error}",
            ).format(error=str(error or "")),
            parent=self.window(),
        )

    # ── Вид ─────────────────────────────────────────────────────────────

    def _apply_page_theme(self, tokens=None, force: bool = False) -> None:
        _ = force
        self._tokens = tokens or get_theme_tokens()
        tokens = self._tokens

        legend_icon = self.__dict__.get("_legend_active_icon")
        if legend_icon is not None:
            legend_icon.set_color(tokens.accent_hex)
        if hasattr(self, "servers_table"):
            try:
                recolor_active_server_rows(self.servers_table, tokens.accent_hex)
            except Exception:
                hidden_error()

    def _refresh_server_rows(self) -> None:
        refresh_server_rows(
            self.servers_table,
            table_state=self._server_table_state,
            channel=CHANNEL,
            language=self._ui_language,
            accent_hex=self._tokens.accent_hex,
        )

    def reset_server_rows(self) -> None:
        reset_servers_table_rows(
            self.servers_table,
            table_state=self._server_table_state,
        )

    def set_ui_language(self, language: str) -> None:
        super().set_ui_language(language)
        self._flow.set_language(self._ui_language)
        card = getattr(self, "_activity_card", None)
        if card is not None:
            card.setTitle(self._tr("page.sharing_activity.title", "Кто подключается"))
            card.setContent(self._tr("page.sharing_activity.open.description", "Журнал: кто брал у этого компьютера файлы обновления и откуда."))
            card.button.setText(self._tr("page.sharing_activity.open", "Открыть"))
        apply_servers_page_language(
            tr_fn=self._tr,
            ui_language=self._ui_language,
            update_card=self.update_card,
            breadcrumb=self._breadcrumb,
            page_title_label=self._page_title_label,
            servers_title_label=self._servers_title_label,
            legend_active_label=self._legend_active_label,
            servers_table=self.servers_table,
            settings_card=self._settings_card,
            toggle_label=self._toggle_label,
            auto_check_card=getattr(self, "_auto_check_card", None),
            share_lan_card=getattr(self, "_share_lan_card", None),
            share_internet_card=getattr(self, "_share_internet_card", None),
            version_info_label=self._version_info_label,
            telegram_card=self._tg_card,
            telegram_info_label=self._tg_info_label,
            telegram_button=self._tg_btn,
            refresh_server_rows=self._refresh_server_rows,
        )

    def get_ui_language(self) -> str:
        return self._ui_language

    def _build_ui(self):
        # ── Custom header (back link + title) ───────────────────────────
        # Hide base title/subtitle and prevent _retranslate_base_texts
        # from re-showing them (it calls setVisible(bool(text))).
        if self.title_label is not None:
            self._title_key = None
            self.title_label.setText("")
            self.title_label.hide()
        if self.subtitle_label is not None:
            self._subtitle_key = None
            self.subtitle_label.setText("")
            self.subtitle_label.hide()

        header_widgets = build_servers_header_widgets(
            tr_fn=self._tr,
            parent=self,
            on_about_clicked=self._on_back_to_about,
        )
        self._breadcrumb = header_widgets.breadcrumb
        self._page_title_label = header_widgets.page_title_label
        self._servers_title_label = header_widgets.servers_title_label
        self._legend_active_label = header_widgets.legend_active_label
        self._legend_active_icon = header_widgets.legend_active_icon

        self.add_widget(header_widgets.header_widget)

        # Update status card: «Подробнее» / «Показать» открывает окно обновления.
        self.update_card = UpdateStatusCard(language=self._ui_language)
        self.update_card.check_clicked.connect(self._request_check_updates)
        self.update_card.details_clicked.connect(self.present_update_dialog)
        self.add_widget(self.update_card)

        # Table header row
        self.add_widget(header_widgets.servers_header_widget)

        # Servers table
        self.servers_table = build_servers_table_widget(tr_fn=self._tr)
        self.add_widget(self.servers_table, stretch=1)

        # Settings card
        settings_widgets = build_servers_settings_section(
            content_parent=self.content,
            tr_fn=self._tr,
            accent_hex=get_theme_tokens().accent_hex,
            auto_check_enabled=self._auto_check_enabled,
            app_version=APP_VERSION,
            channel=CHANNEL,
            setting_card_group_cls=SettingCardGroup,
            settings_card_cls=SettingsCard,
            win11_toggle_row_cls=Win11ToggleRow,
            caption_label_cls=CaptionLabel,
            qhbox_layout_cls=QHBoxLayout,
            on_auto_check_toggled=self._on_auto_check_toggled,
            share_lan_enabled=self._share_lan_enabled,
            on_share_lan_toggled=self._on_share_lan_toggled,
            share_internet_enabled=self._share_internet_enabled,
            on_share_internet_toggled=self._on_share_internet_toggled,
        )
        self._settings_card = settings_widgets.card
        self._auto_check_card = settings_widgets.auto_check_card
        self._share_lan_card = settings_widgets.share_lan_card
        self._share_internet_card = settings_widgets.share_internet_card
        self.auto_check_toggle = settings_widgets.auto_check_toggle
        self._toggle_label = settings_widgets.toggle_label
        self._version_info_label = settings_widgets.version_info_label
        self.add_widget(self._settings_card)
        # Журнал раздачи: кто и откуда брал файлы обновления у этого компьютера.
        self._activity_card = PushSettingCard(
            self._tr("page.sharing_activity.open", "Открыть"),
            FluentIcon.SHARE,
            self._tr("page.sharing_activity.title", "Кто подключается"),
            self._tr("page.sharing_activity.open.description", "Журнал: кто брал у этого компьютера файлы обновления и откуда."),
            self.content,
        )
        self._activity_card.clicked.connect(lambda *_: self._open_activity() if self._open_activity else None)
        self._activity_card.setVisible(self._open_activity is not None)
        self.add_widget(self._activity_card)
        self.add_widget(self._version_info_label)

        # Telegram card
        telegram_widgets = build_servers_telegram_section(
            tr_fn=self._tr,
            accent_hex=self._tokens.accent_hex,
            push_setting_card_cls=PushSettingCard,
            on_open_channel=self._open_telegram_channel,
        )
        self._tg_card = telegram_widgets.card
        self._tg_info_label = telegram_widgets.info_label
        self._tg_btn = telegram_widgets.button
        self.add_widget(self._tg_card)

        self._apply_page_theme(force=True)

    def create_changelog_link_open_worker(self, request_id: int, *, url: str):
        return self._create_changelog_link_open_worker(
            request_id,
            url=url,
            parent=self,
        )

    def _request_changelog_link_open(self, url: str) -> None:
        target = str(url or "").strip()
        state = self._changelog_link_open_state_obj()
        if state.is_busy():
            state.pending = target
            return
        state.pending = None
        self._start_changelog_link_open_worker(target)

    def _start_changelog_link_open_worker(self, url: str) -> None:
        started = self._changelog_link_open_runtime.start_qthread_worker(
            worker_factory=lambda request_id: self.create_changelog_link_open_worker(
                request_id,
                url=url,
            ),
            on_loaded=self._on_changelog_link_open_finished,
            on_failed=self._on_changelog_link_open_failed,
            on_finished=self._on_changelog_link_open_worker_finished,
        )
        worker = (
            started[1]
            if isinstance(started, tuple) and len(started) > 1
            else getattr(self._changelog_link_open_runtime, "worker", None)
        )
        self._changelog_link_open_runtime_worker = worker

    def _on_changelog_link_open_finished(self, request_id: int, result) -> None:
        if not self._changelog_link_open_runtime.is_current(
            request_id,
            cleanup_in_progress=self._cleanup_in_progress,
        ):
            return
        if self._changelog_link_open_state_obj().has_pending():
            return
        if getattr(result, "ok", False):
            return
        self._show_changelog_link_open_error(str(getattr(result, "error", "") or ""))

    def _on_changelog_link_open_failed(self, request_id: int, error: str) -> None:
        if not self._changelog_link_open_runtime.is_current(
            request_id,
            cleanup_in_progress=self._cleanup_in_progress,
        ):
            return
        if self._changelog_link_open_state_obj().has_pending():
            return
        self._show_changelog_link_open_error(str(error or ""))

    def _on_changelog_link_open_worker_finished(self, worker) -> None:
        current_worker = self.__dict__.get("_changelog_link_open_runtime_worker")
        if current_worker is not None and worker is not current_worker:
            return
        self._changelog_link_open_runtime_worker = None
        if self._changelog_link_open_state_obj().has_pending() and not self._cleanup_in_progress:
            self._schedule_changelog_link_open_worker_start()

    def _schedule_changelog_link_open_worker_start(self) -> None:
        self._changelog_link_open_state_obj().schedule_start(
            QTimer.singleShot,
            self._run_scheduled_changelog_link_open_worker_start,
            cleanup_in_progress=self.__dict__.get("_cleanup_in_progress", False),
        )

    def _run_scheduled_changelog_link_open_worker_start(self) -> None:
        pending = self._changelog_link_open_state_obj().take_pending_for_scheduled_start(
            cleanup_in_progress=self.__dict__.get("_cleanup_in_progress", False),
        )
        if pending is None:
            return
        self._start_changelog_link_open_worker(str(pending or "").strip())

    def _changelog_link_open_state_obj(self) -> LatestValueWorkerState:
        state = self.__dict__.get("_changelog_link_open_state")
        runtime = self.__dict__.get("_changelog_link_open_runtime")
        if state is None:
            pending = self.__dict__.pop("_changelog_link_open_pending", None)
            start_scheduled = bool(self.__dict__.pop("_changelog_link_open_start_scheduled", False))
            state = LatestValueWorkerState(
                runtime,
                empty_value=None,
                pending=None if pending is None else str(pending or ""),
                start_scheduled=start_scheduled,
            )
            self.__dict__["_changelog_link_open_state"] = state
        elif getattr(state, "runtime", None) is None and runtime is not None:
            state.runtime = runtime
        return state

    @property
    def _changelog_link_open_pending(self) -> str | None:
        pending = self._changelog_link_open_state_obj().pending
        return None if pending is None else str(pending or "")

    @_changelog_link_open_pending.setter
    def _changelog_link_open_pending(self, value: str | None) -> None:
        self._changelog_link_open_state_obj().pending = None if value is None else str(value or "")

    @property
    def _changelog_link_open_start_scheduled(self) -> bool:
        return bool(self._changelog_link_open_state_obj().start_scheduled)

    @_changelog_link_open_start_scheduled.setter
    def _changelog_link_open_start_scheduled(self, value: bool) -> None:
        self._changelog_link_open_state_obj().start_scheduled = bool(value)

    def _show_changelog_link_open_error(self, error: str) -> None:
        InfoBar.warning(
            title=self._tr("page.servers.telegram.error.title", "Ошибка"),
            content=self._tr(
                "page.servers.telegram.error.open_channel",
                "Не удалось открыть Telegram канал:\n{error}",
            ).format(error=str(error or "")),
            parent=self.window(),
        )

    def _stop_changelog_link_open_worker(self) -> None:
        self._changelog_link_open_state_obj().reset()
        self._changelog_link_open_runtime_worker = None
        self._changelog_link_open_runtime.stop(
            blocking=False,
            warning_prefix="Changelog link open worker",
        )
        self._changelog_link_open_runtime.cancel()

    def _on_back_to_about(self):
        try:
            self._open_about()
        except Exception:
            hidden_error()

    def cleanup(self):
        self._cleanup_in_progress = True
        self._dialog_wait_timer.stop()
        dialog, self._update_dialog = self._update_dialog, None
        if dialog is not None:
            try:
                dialog.reject()
            except RuntimeError:
                pass
        self._stop_changelog_link_open_worker()
        unsubscribe, self._unsubscribe_check = self._unsubscribe_check, None
        if callable(unsubscribe):
            unsubscribe()
        self._check_service.shutdown()
        self._install_service.shutdown()
