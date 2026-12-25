# settings/ui/dpi_page.py
"""Страница настроек DPI"""

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame

from ui.pages.base_page import BasePage
from ui.page_deps.types import DpiRuntimeActions
from settings.mode import (
    ENGINE_WINWS1,
    ENGINE_WINWS2,
    EXE_NAME_WINWS1,
    EXE_NAME_WINWS2,
    ORCHESTRA_MODE,
    ZAPRET1_MODE,
    ZAPRET2_MODE,
    normalize_launch_method,
)
from ui.fluent_widgets import (
    SettingsCard,
)
from ui.accessibility import set_state_text
from core.background.one_shot_worker_runtime import OneShotWorkerRuntime
from core.background.queued_worker_state import QueuedWorkerState
from app.ui_texts import tr as tr_catalog
from ui.theme import get_theme_tokens
from ui.widgets.win11_controls import (
    Win11ComboRow,
    Win11NumberRow,
    Win11RadioOption,
    Win11ToggleRow,
)
from log.log import log
from qfluentwidgets import StrongBodyLabel, CaptionLabel as _CaptionLabel


METHOD_OPTION_TEXT = {
    ZAPRET2_MODE: {
        "title_key": "page.dpi_settings.method.zapret2_mode.title",
        "title": "Zapret 2",
        "desc_key": "page.dpi_settings.method.zapret2_mode.desc",
        "desc": (
            f"Режим Zapret 2 на движке {ENGINE_WINWS2} ({EXE_NAME_WINWS2}) "
            "+ готовые пресеты для быстрого запуска. Поддерживает Lua-код для своих стратегий."
        ),
    },
    ORCHESTRA_MODE: {
        "title_key": "page.dpi_settings.method.orchestra.title",
        "title": "Оркестратор 1.0",
        "desc_key": "page.dpi_settings.method.orchestra.desc",
        "desc": (
            "Автоматическое обучение. Система сама подбирает лучшие стратегии "
            "для каждого домена. Запоминает результаты между запусками."
        ),
    },
    ZAPRET1_MODE: {
        "title_key": "page.dpi_settings.method.zapret1_mode.title",
        "title": "Zapret 1",
        "desc_key": "page.dpi_settings.method.zapret1_mode.desc",
        "desc": (
            f"Режим Zapret 1 на движке {ENGINE_WINWS1} ({EXE_NAME_WINWS1}) "
            "+ готовые пресеты для быстрого запуска. Не использует Lua-код и блобы."
        ),
    },
}


def _legacy_modes_available() -> bool:
    from platforms import Cap, current

    return current().has(Cap.LEGACY_ENGINE_MODES)


def _set_method_description_accessibility(label, text: str) -> None:
    set_state_text(label, f"Описание выбора метода запуска: {text}")


def _set_method_section_accessibility(label, text: str) -> None:
    set_state_text(label, f"Раздел метода запуска: {text}")


class DpiSettingsPage(BasePage):
    """Страница настроек DPI"""
    
    def __init__(
        self,
        parent=None,
        *,
        dpi_settings_feature,
        runtime_actions: DpiRuntimeActions,
        set_status,
        after_launch_method_changed,
    ):
        super().__init__(
            "Настройки DPI",
            "Параметры обхода блокировок",
            parent,
            title_key="page.dpi_settings.title",
            subtitle_key="page.dpi_settings.subtitle",
        )
        self._dpi_settings = dpi_settings_feature
        self._runtime_actions = runtime_actions
        self._set_status = set_status
        self._after_launch_method_changed = after_launch_method_changed
        self._method_card = None
        self._method_desc_label = None
        self._zapret1_header = None
        self._settings_loaded = False
        self._selected_launch_method = ""
        self._dpi_settings_runtime = OneShotWorkerRuntime()
        self._dpi_settings_state = QueuedWorkerState[tuple[str, str]](
            self._dpi_settings_runtime,
        )
        self._build_ui()

    def _tr(self, key: str, default: str, **kwargs) -> str:
        text = tr_catalog(key, language=self._ui_language, default=default)
        if kwargs:
            try:
                return text.format(**kwargs)
            except Exception:
                return text
        return text

    def _zapret2_header_text(self) -> str:
        if _legacy_modes_available():
            return self._tr("page.dpi_settings.section.zapret2", f"Zapret 2 ({EXE_NAME_WINWS2})")
        # Where the engine is not winws2.exe the file name would be wrong.
        return self._tr("page.dpi_settings.section.zapret2_basic", "Zapret 2")

    def _method_option_text(self, method: str) -> tuple[str, str]:
        text = METHOD_OPTION_TEXT[method]
        if method == ZAPRET2_MODE and not _legacy_modes_available():
            return (
                self._tr(text["title_key"], text["title"]),
                self._tr(
                    "page.dpi_settings.method.zapret2_mode.desc_basic",
                    "Режим Zapret 2 + готовые пресеты для быстрого запуска. Поддерживает Lua-код для своих стратегий.",
                ),
            )
        return (
            self._tr(text["title_key"], text["title"]),
            self._tr(text["desc_key"], text["desc"]),
        )

    def _apply_page_theme(self, tokens=None, force: bool = False) -> None:
        _ = force
        theme_tokens = tokens or get_theme_tokens()

        try:
            if hasattr(self, "separator2") and self.separator2 is not None:
                self.separator2.setStyleSheet(f"background-color: {theme_tokens.divider_strong}; margin: 8px 0;")
        except Exception:
            pass

    def _build_ui(self):
        """Строит UI страницы"""

        # Метод запуска
        method_card = SettingsCard(
            self._tr(
                "page.dpi_settings.card.launch_method",
                "Метод запуска стратегий (режим работы программы)",
            )
        )
        self._method_card = method_card
        method_layout = QVBoxLayout()
        method_layout.setSpacing(10)
        
        method_desc = _CaptionLabel(
            self._tr("page.dpi_settings.launch_method.desc", "Выберите способ запуска обхода блокировок")
        )
        self._method_desc_label = method_desc
        _set_method_description_accessibility(method_desc, method_desc.text())
        method_layout.addWidget(method_desc)

        # ═══════════════════════════════════════
        # ZAPRET 2
        # ═══════════════════════════════════════
        self.zapret2_header = StrongBodyLabel(
            self._zapret2_header_text()
        )
        _set_method_section_accessibility(self.zapret2_header, self.zapret2_header.text())
        self.zapret2_header.setContentsMargins(0, 8, 0, 4)
        method_layout.addWidget(self.zapret2_header)

        # Zapret 2 mode - рекомендуется
        self.method_zapret2_mode = Win11RadioOption(
            *self._method_option_text(ZAPRET2_MODE),
            icon_name="fa5s.rocket",
            recommended=True,
            recommended_badge=self._tr("page.dpi_settings.option.recommended", "рекомендуется"),
        )
        self.method_zapret2_mode.clicked.connect(lambda: self._select_method(ZAPRET2_MODE))
        method_layout.addWidget(self.method_zapret2_mode)

        # Оркестр (auto-learning)
        self.method_orchestra = Win11RadioOption(
            *self._method_option_text(ORCHESTRA_MODE),
            icon_name="fa5s.brain",
            icon_color="#9c27b0",
        )
        self.method_orchestra.clicked.connect(lambda: self._select_method(ORCHESTRA_MODE))
        method_layout.addWidget(self.method_orchestra)

        # ───────────────────────────────────────
        # ZAPRET 1
        # ───────────────────────────────────────
        zapret1_header = StrongBodyLabel(
            self._tr("page.dpi_settings.section.zapret1", f"Zapret 1 ({EXE_NAME_WINWS1})")
        )
        self._zapret1_header = zapret1_header
        _set_method_section_accessibility(zapret1_header, zapret1_header.text())
        zapret1_header.setContentsMargins(0, 12, 0, 4)
        method_layout.addWidget(zapret1_header)

        # Zapret 1 mode
        self.method_zapret1_mode = Win11RadioOption(
            *self._method_option_text(ZAPRET1_MODE),
            icon_name="fa5s.rocket",
            icon_color="#ff9800",
        )
        self.method_zapret1_mode.clicked.connect(lambda: self._select_method(ZAPRET1_MODE))
        method_layout.addWidget(self.method_zapret1_mode)

        # Разделитель 2
        if not _legacy_modes_available():
            # Linux has one engine (Zapret 2); Zapret 1 and the Orchestra have none there.
            self.method_orchestra.setVisible(False)
            zapret1_header.setVisible(False)
            self.method_zapret1_mode.setVisible(False)

        self.separator2 = QFrame()
        self.separator2.setFrameShape(QFrame.Shape.HLine)
        self.separator2.setFixedHeight(1)
        method_layout.addWidget(self.separator2)

        method_card.add_layout(method_layout)
        self.layout.addWidget(method_card)

        self.layout.addStretch()

        # Apply token-driven accents/dividers.
        self._apply_page_theme(force=True)

    def _load_settings(self):
        """Загружает настройки"""
        if self._settings_loaded:
            return
        self._settings_loaded = True
        self._request_dpi_initial_state_load()

    def create_dpi_settings_worker(self, request_id: int, *, action: str, method: str = ""):
        return self._dpi_settings.create_dpi_settings_worker(
            request_id,
            action=action,
            method=method,
            parent=self,
        )

    def _request_dpi_initial_state_load(self) -> None:
        self._request_dpi_settings_action("load_initial_state")

    def _request_launch_method_apply(self, method: str) -> None:
        self._request_dpi_settings_action("apply_launch_method", method)

    def _request_dpi_settings_action(self, action: str, method: str = "") -> None:
        payload = (str(action or "").strip(), str(method or "").strip())
        state = self._dpi_settings_state_obj()
        if state.is_busy():
            state.append(payload)
            self._coalesce_dpi_settings_pending()
            return
        self._start_dpi_settings_worker(payload)

    def _coalesce_dpi_settings_pending(self) -> None:
        latest_load: tuple[str, str] | None = None
        latest_apply: tuple[str, str] | None = None
        for payload in self._dpi_settings_state_obj().pending:
            if payload[0] == "load_initial_state":
                latest_load = payload
            elif payload[0] == "apply_launch_method":
                latest_apply = payload
        self._dpi_settings_state_obj().pending = [
            payload for payload in (latest_load, latest_apply) if payload is not None
        ]

    def _dpi_settings_state_obj(self) -> QueuedWorkerState[tuple[str, str]]:
        state = self.__dict__.get("_dpi_settings_state")
        runtime = self.__dict__.get("_dpi_settings_runtime")
        if state is None:
            pending = [
                (str(item[0] if item else ""), str(item[1] if item else ""))
                for item in list(self.__dict__.pop("_dpi_settings_pending", []) or [])
            ]
            start_scheduled = bool(self.__dict__.pop("_dpi_settings_start_scheduled", False))
            state = QueuedWorkerState[tuple[str, str]](
                runtime,
                pending=pending,
                start_scheduled=start_scheduled,
            )
            self.__dict__["_dpi_settings_state"] = state
        elif getattr(state, "runtime", None) is None and runtime is not None:
            state.runtime = runtime
        return state

    @property
    def _dpi_settings_pending(self) -> list[tuple[str, str]]:
        return self._dpi_settings_state_obj().pending

    @_dpi_settings_pending.setter
    def _dpi_settings_pending(self, value: list[tuple[str, str]]) -> None:
        self._dpi_settings_state_obj().pending = [
            (str(item[0] if item else ""), str(item[1] if item else ""))
            for item in list(value or [])
        ]

    @property
    def _dpi_settings_start_scheduled(self) -> bool:
        return bool(self._dpi_settings_state_obj().start_scheduled)

    @_dpi_settings_start_scheduled.setter
    def _dpi_settings_start_scheduled(self, value: bool) -> None:
        self._dpi_settings_state_obj().start_scheduled = bool(value)

    def _start_dpi_settings_worker(self, payload: tuple[str, str]) -> None:
        self._dpi_settings_runtime.start_qthread_worker(
            worker_factory=lambda request_id: self.create_dpi_settings_worker(
                request_id,
                action=payload[0],
                method=payload[1],
            ),
            on_loaded=self._on_dpi_settings_worker_completed,
            on_failed=self._on_dpi_settings_worker_failed,
            on_finished=self._on_dpi_settings_worker_finished,
            loaded_signal_name="completed",
        )

    def _on_dpi_settings_worker_completed(self, request_id: int, action: str, result) -> None:
        if not self._dpi_settings_runtime.is_current(
            request_id,
            cleanup_in_progress=self._cleanup_in_progress,
        ):
            return
        if not isinstance(result, dict):
            return
        if action == "load_initial_state":
            initial = result.get("initial")
            if initial is not None:
                self._apply_dpi_initial_state(initial)
            return
        if action == "apply_launch_method":
            next_method = str(result.get("launch_method") or "").strip()
            visibility = result.get("visibility")
            if not next_method or visibility is None:
                return
            self._update_method_selection(next_method)
            self._apply_visibility(visibility)
            self._runtime_actions.handle_launch_method_changed(
                next_method,
                autostart_enabled=bool(result.get("autostart_enabled", False)),
                set_status=self._set_status,
            )
            self._after_launch_method_changed(next_method)

    def _on_dpi_settings_worker_failed(self, request_id: int, action: str, error: str) -> None:
        if not self._dpi_settings_runtime.is_current(
            request_id,
            cleanup_in_progress=self._cleanup_in_progress,
        ):
            return
        if action == "load_initial_state":
            self._settings_loaded = False
        log(f"Ошибка DPI-настроек ({action}): {error}", "ERROR")

    def _on_dpi_settings_worker_finished(self, worker) -> None:
        if not self._is_current_worker_finish(self.__dict__.get("_dpi_settings_runtime"), worker):
            return
        if self._cleanup_in_progress:
            return
        pending = self._dpi_settings_state_obj().pop_next()
        if pending is not None:
            self._schedule_dpi_settings_worker_start(pending)

    def _schedule_dpi_settings_worker_start(self, payload: tuple[str, str]) -> None:
        if self.__dict__.get("_cleanup_in_progress", False):
            return
        queued = (str(payload[0] if payload else ""), str(payload[1] if payload else ""))
        state = self._dpi_settings_state_obj()
        if state.start_scheduled:
            state.append(queued)
            self._coalesce_dpi_settings_pending()
            return
        state.start_scheduled = True
        QTimer.singleShot(0, lambda value=queued: self._run_scheduled_dpi_settings_worker_start(value))

    def _run_scheduled_dpi_settings_worker_start(self, payload: tuple[str, str]) -> None:
        self._dpi_settings_state_obj().start_scheduled = False
        if self.__dict__.get("_cleanup_in_progress", False):
            return
        self._start_dpi_settings_worker(payload)

    def _apply_dpi_initial_state(self, initial) -> None:
        try:
            self._update_method_selection(initial.launch_method)
            self._apply_visibility(initial.visibility)

        except Exception as e:
            self._settings_loaded = False
            log(f"Ошибка загрузки настроек DPI: {e}", "WARNING")

    def _run_runtime_init_once(self) -> None:
        self._load_settings()

    def on_page_activated(self) -> None:
        self._run_runtime_init_once()

    def onboarding_target(self, name: str):
        """Экскурсия показывает карточку с тремя режимами работы."""
        if name == "modes":
            return self.__dict__.get("_method_card")
        return None

    def _update_method_selection(self, method: str):
        """Обновляет визуальное состояние выбора метода"""
        selected_method = normalize_launch_method(method, default="")
        self._selected_launch_method = selected_method
        self.method_zapret2_mode.setSelected(selected_method == ZAPRET2_MODE)
        self.method_zapret1_mode.setSelected(selected_method == ZAPRET1_MODE)
        self.method_orchestra.setSelected(selected_method == ORCHESTRA_MODE)
    
    def _select_method(self, method: str):
        """Обработчик выбора метода"""
        try:
            selected_method = normalize_launch_method(method, default="")
            if selected_method and selected_method != str(method or "").strip().lower():
                # The mode has no engine on this system (Zapret 1 / Orchestra on Linux). The page hides its card, but
                # while the page is rebuilt there is no selected mode yet and a stray click used to reach the launch
                # code with the raw name and start a Zapret 1 preset ("--wf-tcp" has no nftables translation).
                log(f"Режим {method} недоступен в этой системе: выбор проигнорирован", "WARNING")
                return
            if selected_method and selected_method == str(
                self.__dict__.get("_selected_launch_method", "") or ""
            ).strip().lower():
                return
            visibility = self._dpi_settings.describe_visibility(method)
            self._update_method_selection(method)
            self._apply_visibility(visibility)
            self._request_launch_method_apply(method)
        except Exception as e:
            log(f"Ошибка смены метода: {e}", "ERROR")

    def _is_current_worker_finish(self, runtime, worker) -> bool:
        request_id = getattr(worker, "_request_id", None)
        if request_id is None:
            current_worker = getattr(runtime, "worker", None)
            if current_worker is not None:
                return worker is current_worker
            return True
        if runtime is None:
            return False
        try:
            return int(request_id) == int(getattr(runtime, "request_id", -1))
        except (TypeError, ValueError):
            return False

    def _update_filters_visibility(self, method: str | None = None):
        """Обновляет видимость фильтров и секций"""
        try:
            resolved_method = str(method or self._dpi_settings.get_launch_method()).strip().lower()
            visibility = self._dpi_settings.describe_visibility(resolved_method)
            self._apply_visibility(visibility)

        except Exception:
            pass

    def _apply_visibility(self, visibility) -> None:
        # Настройки оркестратора живут на его странице «Настройки оркестратора».
        _ = visibility

    def _sync_visible_settings(self, method: str | None = None, visibility=None) -> None:
        try:
            resolved_visibility = visibility
            if resolved_visibility is None:
                self._request_dpi_initial_state_load()
                return

        except Exception as e:
            log(f"Ошибка синхронизации видимых настроек DPI: {e}", "WARNING")

    def set_ui_language(self, language: str) -> None:
        super().set_ui_language(language)

        if self._method_card is not None:
            self._method_card.set_title(
                self._tr(
                    "page.dpi_settings.card.launch_method",
                    "Метод запуска стратегий (режим работы программы)",
                )
            )
        if self._method_desc_label is not None:
            self._method_desc_label.setText(
                self._tr("page.dpi_settings.launch_method.desc", "Выберите способ запуска обхода блокировок")
            )
            _set_method_description_accessibility(self._method_desc_label, self._method_desc_label.text())

        if hasattr(self, "zapret2_header") and self.zapret2_header is not None:
            self.zapret2_header.setText(self._zapret2_header_text())
            _set_method_section_accessibility(self.zapret2_header, self.zapret2_header.text())
        if self._zapret1_header is not None:
            self._zapret1_header.setText(self._tr("page.dpi_settings.section.zapret1", f"Zapret 1 ({EXE_NAME_WINWS1})"))
            _set_method_section_accessibility(self._zapret1_header, self._zapret1_header.text())

        self.method_zapret2_mode.set_texts(
            *self._method_option_text(ZAPRET2_MODE),
            recommended_badge=self._tr("page.dpi_settings.option.recommended", "рекомендуется"),
        )
        self.method_orchestra.set_texts(
            *self._method_option_text(ORCHESTRA_MODE),
        )
        self.method_zapret1_mode.set_texts(
            *self._method_option_text(ZAPRET1_MODE),
        )

    def cleanup(self) -> None:
        self._dpi_settings_state_obj().reset()
        self._dpi_settings_runtime.stop(
            blocking=False,
            log_fn=log,
            warning_prefix="DPI-настройки",
        )
        self._dpi_settings_runtime.cancel()
        super().cleanup()
