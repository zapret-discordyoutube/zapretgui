# orchestra/ui/page.py
"""Страница «Оркестратор»: состояние, лента событий, сайты и их стратегии, история запусков.

Страница только показывает и передаёт действия: что показывать, решают чистые модули
orchestra.status (состояние), orchestra.event_view (строки ленты) и orchestra.control
(сайты, действия, журналы). Чтение базы и действия идут в фоне (orchestra.ui.background);
события движка страница забирает из памяти runner-а по номеру, поэтому видит и то,
что случилось до её открытия.
"""

from __future__ import annotations

import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QAbstractItemView, QHBoxLayout, QHeaderView, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    Action,
    BodyLabel,
    BreadcrumbBar,
    CaptionLabel,
    CardWidget,
    CheckBox,
    ComboBox,
    FluentIcon,
    InfoBar,
    ListWidget,
    PushButton,
    RoundMenu,
    SearchLineEdit,
    StrongBodyLabel,
    TableView,
    TitleLabel,
    TextBrowser,
    PlainTextEdit,
    PrimaryPushButton,
)

from log.log import log
from orchestra.event_view import feed_line, matches
from orchestra.control import POOL_TITLES
from orchestra.status import Status, facts_from, status_of
from orchestra.ui.background import Background
from orchestra.ui.sites_model import SitesFilter, SitesModel
from orchestra.ui.widgets import StatTile, section_card
from ui.pulsing_dot import PulsingDot
from ui.accessibility import set_breadcrumb_accessibility, set_control_accessibility
from ui.navigation.history import ScreenState
from ui.pages.base_page import BasePage
from ui.theme import get_theme_tokens
from app.ui_texts import tr as tr_catalog

FEED_MAX_LINES = 1500
EVENTS_POLL_MS = 500
DATA_REFRESH_MS = 4000

# states in which the engine is running: the dot beats
_BEATING = frozenset({Status.WAITING, Status.LEARNING, Status.WORKING, Status.RELEARNING})

_STATUS_COLORS = {
    Status.STOPPED: "#8a8a8a",
    Status.FAILED: "#e5484d",
    Status.WAITING: "#3b82f6",
    Status.LEARNING: "#f59e0b",
    Status.WORKING: "#22c55e",
    Status.RELEARNING: "#f97316",
}


def _card(parent, title: str, icon=None) -> tuple[CardWidget, QVBoxLayout]:
    return section_card(parent, title, icon)


class OrchestraPage(BasePage):
    SCREEN_MAIN = ""
    SCREEN_HISTORY = "history"

    def __init__(self, parent=None, *, orchestra_feature, is_runtime_running=None, launch_control=None):
        super().__init__(
            "Оркестратор",
            "Сам подбирает стратегию обхода для каждого сайта и запоминает ту, что сработала.",
            parent,
            title_key="page.orchestra.title",
            subtitle_key="page.orchestra.subtitle",
        )
        self._orchestra = orchestra_feature
        self._is_runtime_running = is_runtime_running
        # the shared start/stop switch of the program (ui.launch_control): the same one as on «Управление Zapret 2» and in the tray
        self._launch_control = launch_control
        self._data_bg = Background()
        self._action_bg = Background()
        self._logs_bg = Background()
        self._event_seq = 0
        self._feed_lines = []
        self._locked_sites = 0
        self._screen = self.SCREEN_MAIN
        self._open_log_id = ""

        self._events_timer = QTimer(self)
        self._events_timer.setInterval(EVENTS_POLL_MS)
        self._events_timer.timeout.connect(self._poll_events)
        self._data_timer = QTimer(self)
        self._data_timer.setInterval(DATA_REFRESH_MS)
        self._data_timer.timeout.connect(self._reload_data)

        self._build_ui()

    def _t(self, key: str, default: str) -> str:
        return tr_catalog(key, language=self._ui_language, default=default)

    # ---------------------------------------------------------------- build
    def _build_ui(self) -> None:
        self.breadcrumb = BreadcrumbBar(self)
        self.breadcrumb.currentItemChanged.connect(self._on_breadcrumb)
        self.breadcrumb.setVisible(False)
        self.layout.addWidget(self.breadcrumb)

        self.stack = QStackedWidget(self)
        self.layout.addWidget(self.stack)
        self.main_view = QWidget(self.stack)
        self.history_view = QWidget(self.stack)
        self.stack.addWidget(self.main_view)
        self.stack.addWidget(self.history_view)
        self._build_main(self.main_view)
        self._build_history(self.history_view)

    def _build_main(self, root: QWidget) -> None:
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # состояние
        card, box = _card(root, self._t("page.orchestra.section.status", "Состояние"), FluentIcon.SPEED_HIGH)
        self.status_card = card
        row = QHBoxLayout()
        # the same beating dot as on «Управление Zapret 2»: it beats while the orchestrator runs
        self.status_dot = PulsingDot(card, size=22)
        self.status_title = StrongBodyLabel("—", card)
        row.addWidget(self.status_dot)
        row.addWidget(self.status_title)
        row.addStretch(1)
        self.start_btn = PrimaryPushButton(FluentIcon.PLAY, "Запустить", card)
        self.start_btn.clicked.connect(self._toggle_launch)
        self.start_btn.setVisible(self._launch_control is not None)
        row.addWidget(self.start_btn)
        self.history_btn = PushButton(FluentIcon.HISTORY, "История запусков", card)
        self.history_btn.clicked.connect(self._open_history)
        row.addWidget(self.history_btn)
        box.addLayout(row)
        self.status_detail = BodyLabel("", card)
        self.status_detail.setWordWrap(True)
        box.addWidget(self.status_detail)
        # плитки с числами: сколько сайтов знает, сколько закрепил, что за этот запуск
        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        self._tiles = {}
        for key, caption, icon, color in (
            ("sites", "сайтов знает", FluentIcon.GLOBE, "#60a5fa"),
            ("locked", "закреплено", FluentIcon.PIN, "#f59e0b"),
            ("success", "успехов за запуск", FluentIcon.ACCEPT, "#22c55e"),
            ("fail", "неудач за запуск", FluentIcon.CLOSE, "#e5484d"),
        ):
            tile = StatTile(caption, icon, color, card)
            tiles.addWidget(tile, 1)
            self._tiles[key] = tile
        box.addLayout(tiles)
        self.counters = CaptionLabel("", card)
        self.counters.setVisible(False)
        box.addWidget(self.counters)
        layout.addWidget(card)

        # лента событий
        card, box = _card(root, self._t("page.orchestra.section.feed", "Что происходит"), FluentIcon.MESSAGE)
        row = QHBoxLayout()
        self.feed_search = SearchLineEdit(card)
        self.feed_search.setPlaceholderText("Сайт или стратегия")
        self.feed_search.textChanged.connect(self._render_feed)
        row.addWidget(self.feed_search, 1)
        self.feed_important = CheckBox("Только важное", card)
        self.feed_important.stateChanged.connect(lambda *_: self._render_feed())
        row.addWidget(self.feed_important)
        self.feed_copy = PushButton(FluentIcon.COPY, "Копировать", card)
        self.feed_copy.clicked.connect(self._copy_feed)
        row.addWidget(self.feed_copy)
        box.addLayout(row)
        self.feed = TextBrowser(card)
        self.feed.setMinimumHeight(260)
        self.feed.setOpenLinks(False)
        set_control_accessibility(self.feed, name="Лента событий оркестратора", description="Закрепления, успехи и неудачи стратегий по сайтам, новые сверху")
        box.addWidget(self.feed)
        layout.addWidget(card)

        # сайты
        card, box = _card(root, self._t("page.orchestra.section.sites", "Сайты"), FluentIcon.GLOBE)
        row = QHBoxLayout()
        self.sites_search = SearchLineEdit(card)
        self.sites_search.setPlaceholderText("Найти сайт")
        row.addWidget(self.sites_search, 1)
        self.pool_combo = ComboBox(card)
        self.pool_combo.addItem("Все протоколы", userData="")
        for key, title in POOL_TITLES.items():
            self.pool_combo.addItem(title, userData=key)
        row.addWidget(self.pool_combo)
        box.addLayout(row)
        self.sites_hint = CaptionLabel("Правая кнопка по сайту: закрепить другую стратегию, снять закрепление, запретить стратегию, забыть сайт.", card)
        self.sites_hint.setWordWrap(True)
        box.addWidget(self.sites_hint)
        self.sites_model = SitesModel(self)
        self.sites_filter = SitesFilter(self)
        self.sites_filter.setSourceModel(self.sites_model)
        self.sites_search.textChanged.connect(self.sites_filter.set_text)
        self.pool_combo.currentIndexChanged.connect(lambda *_: self.sites_filter.set_pool(self.pool_combo.currentData() or ""))
        self.sites = TableView(card)
        self.sites.setModel(self.sites_filter)
        self.sites.setSortingEnabled(True)
        self.sites.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.sites.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.sites.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sites.verticalHeader().hide()
        # short columns (protocol, successes, state) take their text width, the names share the rest;
        # no wrapping: "100% (3/3)" and "🔒 закреплена" stay on one line (22.0.0.5 wrapped and cut them)
        header = self.sites.horizontalHeader()
        for column, mode in (
            (0, QHeaderView.ResizeMode.Stretch),
            (1, QHeaderView.ResizeMode.ResizeToContents),
            (2, QHeaderView.ResizeMode.Stretch),
            (3, QHeaderView.ResizeMode.ResizeToContents),
            (4, QHeaderView.ResizeMode.ResizeToContents),
        ):
            header.setSectionResizeMode(column, mode)
        self.sites.setWordWrap(False)
        self.sites.setMinimumHeight(380)
        self.sites.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sites.customContextMenuRequested.connect(self._sites_menu)
        set_control_accessibility(self.sites, name="Сайты оркестратора", description="Сайт, протокол, стратегия, успехи и состояние. Действия — по правой кнопке")
        box.addWidget(self.sites)
        self.sites_empty = CaptionLabel("Сайтов пока нет: оркестратор их запомнит, когда вы откроете их в браузере.", card)
        box.addWidget(self.sites_empty)
        layout.addWidget(card)
        layout.addStretch(1)

    def _build_history(self, root: QWidget) -> None:
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        card, box = _card(root, self._t("page.orchestra.section.history", "История запусков"), FluentIcon.HISTORY)
        box.addWidget(CaptionLabel("Каждый запуск оркестратора пишет свой журнал событий. Хранятся последние 10.", card))
        row = QHBoxLayout()
        self.folder_btn = PushButton(FluentIcon.FOLDER, "Открыть папку журналов", card)
        self.folder_btn.clicked.connect(self._open_logs_folder)
        row.addWidget(self.folder_btn)
        self.delete_log_btn = PushButton(FluentIcon.DELETE, "Удалить выбранный", card)
        self.delete_log_btn.clicked.connect(self._delete_selected_log)
        row.addWidget(self.delete_log_btn)
        self.clear_logs_btn = PushButton(FluentIcon.BROOM, "Удалить все, кроме текущего", card)
        self.clear_logs_btn.clicked.connect(self._clear_logs)
        row.addWidget(self.clear_logs_btn)
        row.addStretch(1)
        box.addLayout(row)
        self.logs_list = ListWidget(card)
        self.logs_list.setMinimumHeight(180)
        self.logs_list.itemClicked.connect(lambda item: self._open_log(item.data(Qt.ItemDataRole.UserRole)))
        box.addWidget(self.logs_list)
        self.log_view = PlainTextEdit(card)
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(360)
        self.log_view.setPlaceholderText("Выберите журнал в списке")
        box.addWidget(self.log_view)
        layout.addWidget(card)
        layout.addStretch(1)

    # ---------------------------------------------------------------- lifecycle
    def on_page_activated(self) -> None:
        self._poll_events()
        # an empty feed says what to do instead of standing as a blank box
        self._render_feed()
        self._reload_data()
        self._events_timer.start()
        self._data_timer.start()

    def on_page_hidden(self) -> None:
        self._events_timer.stop()
        self._data_timer.stop()

    def cleanup(self) -> None:
        self._events_timer.stop()
        self._data_timer.stop()
        for bg in (self._data_bg, self._action_bg, self._logs_bg):
            bg.close()
        super().cleanup()

    def _runner(self):
        try:
            return self._orchestra.ensure_runner()
        except Exception as exc:  # noqa: BLE001
            log(f"Оркестратор недоступен: {exc}", "WARNING")
            return None

    def _service(self):
        return self._orchestra.service()

    # ---------------------------------------------------------------- events and status
    def _colors(self) -> dict[str, str]:
        tokens = get_theme_tokens()
        return {"good": "#22c55e", "bad": "#e5484d", "warn": "#f59e0b", "muted": tokens.fg_faint, "fg": tokens.fg, "chip": tokens.surface_bg_hover}

    def _poll_events(self) -> None:
        runner = self._runner()
        if runner is None:
            return
        seq, events = runner.events_since(self._event_seq)
        if seq < self._event_seq:
            # a new session started: its events are counted from 1 again
            self._event_seq, self._feed_lines = 0, []
            seq, events = runner.events_since(0)
        self._event_seq = seq
        colors = self._colors()
        changed = False
        for event in events:
            line = feed_line(event, colors)
            if line is not None:
                self._feed_lines.append(line)
                changed = True
        if len(self._feed_lines) > FEED_MAX_LINES:
            self._feed_lines = self._feed_lines[-FEED_MAX_LINES:]
        if changed:
            self._render_feed()
        self._render_status(runner)

    def _render_feed(self, *_args) -> None:
        text = self.feed_search.text()
        important = self.feed_important.isChecked()
        shown = [line.html for line in reversed(self._feed_lines) if matches(line, text=text, only_important=important)]
        if not shown:
            empty = "Событий пока нет. Откройте сайт в браузере — здесь появится, какая стратегия сработала." if not self._feed_lines else "Нет событий под этот фильтр."
            self.feed.setHtml(f'<p style="color:{self._colors()["muted"]}">{empty}</p>')
            return
        self.feed.setHtml('<div style="line-height:150%">' + "<br>".join(shown[:400]) + "</div>")

    def _render_status(self, runner) -> None:
        view = status_of(facts_from(runner, locked_sites=self._locked_sites, now=time.time()))
        color = _STATUS_COLORS.get(view.status, "#888")
        self.status_dot.set_color(color)
        if view.status in _BEATING:
            self.status_dot.start_pulse()
        else:
            self.status_dot.stop_pulse()
        self.status_title.setStyleSheet(f"color: {color};")
        self.status_title.setText(view.title)
        self.status_detail.setText(view.detail)
        counts = getattr(runner, "session_counts", {}) or {}
        self._tiles["success"].set_value(counts.get("success", 0))
        self._tiles["fail"].set_value(counts.get("fail", 0))
        self._tiles["locked"].set_value(max(self._locked_sites, 0))
        self.counters.setText(
            f"За этот запуск: закреплений {counts.get('lock', 0)} · успехов {counts.get('success', 0)} · неудач {counts.get('fail', 0)}"
        )
        set_control_accessibility(self.status_title, name=f"Состояние оркестратора: {view.title}", description=view.detail)
        self._render_launch_button()

    def _render_launch_button(self) -> None:
        control = self._launch_control
        if control is None:
            return
        from ui.launch_control import toggle_action_for_phase

        preparing = bool(control.is_preparing())
        action = "" if preparing else toggle_action_for_phase(control.phase())
        if action == "stop":
            self.start_btn.setText("Остановить")
            self.start_btn.setIcon(FluentIcon.PAUSE)
        else:
            self.start_btn.setText("Запустить" if action == "start" else "Подождите…")
            self.start_btn.setIcon(FluentIcon.PLAY)
        self.start_btn.setEnabled(bool(action))
        set_control_accessibility(self.start_btn, name=f"{self.start_btn.text()} оркестратор" if action else "Оркестратор запускается или останавливается")

    def _toggle_launch(self) -> None:
        if self._launch_control is None:
            return
        self._launch_control.toggle()
        self._render_launch_button()

    def onboarding_target(self, name: str):
        """Targets of the «How to use the program» tour on the orchestrator page."""
        if name == "status":
            return self.status_card
        return None

    def _copy_feed(self) -> None:
        QGuiApplication.clipboard().setText("\n".join(line.text for line in self._feed_lines))
        InfoBar.success("Скопировано", "Лента событий в буфере обмена", parent=self.window(), duration=1500)

    # ---------------------------------------------------------------- sites
    def _reload_data(self) -> None:
        service = self._service()
        self._data_bg.run(lambda: (service.overview(), service.sites()), self._apply_data)

    def _apply_data(self, result) -> None:
        overview, rows = result
        self._locked_sites = overview.locked
        self._tiles["sites"].set_value(overview.sites)
        self._tiles["locked"].set_value(overview.locked)
        self.sites_model.set_rows(rows)
        self.sites_empty.setVisible(not rows)
        runner = self._runner()
        if runner is not None:
            self._render_status(runner)

    def _selected_site(self):
        index = self.sites.currentIndex()
        if not index.isValid():
            return None
        return self.sites_model.row_at(self.sites_filter.mapToSource(index).row())

    def _sites_menu(self, pos) -> None:
        index = self.sites.indexAt(pos)
        if index.isValid():
            self.sites.setCurrentIndex(index)
        row = self._selected_site()
        if row is None:
            return
        menu = RoundMenu(parent=self)
        menu.addAction(Action(FluentIcon.PIN, "Закрепить другую стратегию…", triggered=lambda: self._choose_and_pin(row)))
        if row.locked:
            menu.addAction(Action(FluentIcon.UNPIN, "Снять закрепление", triggered=lambda: self._act("unpin", row)))
        if row.strategy:
            menu.addAction(Action(FluentIcon.CANCEL, f"Запретить {row.strategy}", triggered=lambda: self._act("ban", row)))
        for banned in row.banned:
            menu.addAction(Action(FluentIcon.ACCEPT, f"Разрешить {banned}", triggered=lambda _=False, sid=banned: self._act("unban", row, sid)))
        menu.addSeparator()
        menu.addAction(Action(FluentIcon.DELETE, "Забыть сайт (подобрать заново)", triggered=lambda: self._act("forget", row)))
        menu.addAction(Action(FluentIcon.REMOVE_FROM, "Не трогать сайт (белый список)", triggered=lambda: self._act("whitelist", row)))
        menu.addAction(Action(FluentIcon.COPY, "Копировать имя сайта", triggered=lambda: QGuiApplication.clipboard().setText(row.host)))
        menu.exec(self.sites.viewport().mapToGlobal(pos))

    def _choose_and_pin(self, row) -> None:
        service = self._service()
        self._action_bg.run(
            lambda: (service.pool_strategies(row.pool), service.strategy_stats(row.host, row.pool)),
            lambda data: self._show_pin_dialog(row, *data),
            self._action_failed,
        )

    def _show_pin_dialog(self, row, strategies, tried) -> None:
        from orchestra.ui.strategy_dialog import StrategyDialog

        dialog = StrategyDialog(
            self,
            title=f"Стратегия для {row.host}",
            hint=f"Протокол {POOL_TITLES.get(row.pool, row.pool)}. Сверху — стратегии, которые уже пробовали для этого сайта.",
            strategies=strategies,
            tried=tried,
        )
        if dialog.exec() and dialog.chosen:
            self._act("pin", row, dialog.chosen)

    _ACTION_TEXT = {
        "pin": "Стратегия {strategy} закреплена за {host}",
        "unpin": "Закрепление {host} снято",
        "ban": "Стратегия {strategy} запрещена для {host}",
        "unban": "Стратегия {strategy} снова разрешена для {host}",
        "forget": "{host} забыт: стратегия подберётся заново",
        "whitelist": "{host} добавлен в белый список: оркестратор его не трогает",
    }

    def _act(self, action: str, row, strategy: str = "") -> None:
        service = self._service()
        strategy = strategy or row.strategy
        calls = {
            "pin": lambda: service.pin(row.host, row.pool, strategy),
            "unpin": lambda: service.unpin(row.host, row.pool),
            "ban": lambda: service.ban(row.host, row.pool, strategy),
            "unban": lambda: service.unban(row.host, row.pool, strategy),
            "forget": lambda: service.forget(row.host, row.pool),
            "whitelist": lambda: service.whitelist_add(row.host),
        }
        text = self._ACTION_TEXT[action].format(host=row.host, strategy=strategy)

        def done(restarted) -> None:
            suffix = " Оркестратор перезапущен." if restarted is True and action != "whitelist" else ""
            InfoBar.success("Готово", text + suffix, parent=self.window(), duration=2500)
            self._reload_data()

        self._action_bg.run(calls[action], done, self._action_failed)

    def _action_failed(self, error: str) -> None:
        InfoBar.error("Не получилось", error, parent=self.window(), duration=5000)

    # ---------------------------------------------------------------- history screen
    def _set_screen(self, screen: str, *, log_id: str = "") -> None:
        self._screen = screen
        self._open_log_id = log_id
        history = screen == self.SCREEN_HISTORY
        self.stack.setCurrentWidget(self.history_view if history else self.main_view)
        self.breadcrumb.setVisible(history)
        self._rebuild_breadcrumb()
        if history:
            self._reload_logs()
        self.navigation_screen_changed.emit()

    def _rebuild_breadcrumb(self) -> None:
        items = [("main", "Оркестратор"), ("history", "История запусков")]
        if self._open_log_id:
            items.append(("log", self._open_log_id))
        self.breadcrumb.blockSignals(True)
        try:
            self.breadcrumb.clear()
            for key, text in items:
                self.breadcrumb.addItem(key, text)
            set_breadcrumb_accessibility(self.breadcrumb, tuple(text for _key, text in items))
        finally:
            self.breadcrumb.blockSignals(False)

    def _on_breadcrumb(self, key: str) -> None:
        if key == "main":
            self._set_screen(self.SCREEN_MAIN)
        elif key == "history":
            self._open_log_id = ""
            self.log_view.clear()
            self._set_screen(self.SCREEN_HISTORY)
        else:
            self._rebuild_breadcrumb()

    def _open_history(self) -> None:
        self._set_screen(self.SCREEN_HISTORY)

    def show_site(self, host: str) -> None:
        """Opened from BlockCheck: the «Сайты» table filtered to this site, scrolled into view."""
        self._set_screen(self.SCREEN_MAIN)
        self.pool_combo.setCurrentIndex(0)
        self.sites_search.setText(str(host or "").strip())
        self.ensureWidgetVisible(self.sites)

    def navigation_screen(self) -> ScreenState:
        if self._screen == self.SCREEN_HISTORY:
            return ScreenState(key="history", title="История запусков")
        return ScreenState()

    def restore_navigation_screen(self, screen: ScreenState) -> bool:
        if screen.key == "history":
            self._set_screen(self.SCREEN_HISTORY)
            return True
        if not screen.key:
            self._set_screen(self.SCREEN_MAIN)
            return True
        return False

    def _reload_logs(self) -> None:
        service = self._service()
        self._logs_bg.run(service.logs, self._apply_logs, self._action_failed)

    def _apply_logs(self, logs) -> None:
        from PyQt6.QtWidgets import QListWidgetItem

        self.logs_list.clear()
        for entry in logs:
            current = "  · идёт сейчас" if entry.get("is_current") else ""
            item = QListWidgetItem(f"{entry.get('created', '')}   {entry.get('size_str', '')}{current}")
            item.setIcon((FluentIcon.PLAY if entry.get("is_current") else FluentIcon.DOCUMENT).icon())
            item.setData(Qt.ItemDataRole.UserRole, entry.get("id"))
            self.logs_list.addItem(item)
        if not logs:
            self.log_view.setPlainText("Журналов пока нет: они появятся после первого запуска оркестратора.")

    def _open_log(self, log_id) -> None:
        if not log_id:
            return
        service = self._service()
        self._open_log_id = str(log_id)
        self._rebuild_breadcrumb()
        self._logs_bg.run(lambda: service.log_text(str(log_id)), lambda text: self.log_view.setPlainText(text or "Журнал пуст"), self._action_failed)

    def _delete_selected_log(self) -> None:
        item = self.logs_list.currentItem()
        if item is None:
            return
        service = self._service()
        log_id = str(item.data(Qt.ItemDataRole.UserRole))
        self._logs_bg.run(lambda: service.delete_log(log_id), lambda ok: (self.log_view.clear(), self._reload_logs()) if ok else self._action_failed("Текущий журнал удалить нельзя"), self._action_failed)

    def _clear_logs(self) -> None:
        service = self._service()
        self._logs_bg.run(service.clear_logs, lambda _n: (self.log_view.clear(), self._reload_logs()), self._action_failed)

    def _open_logs_folder(self) -> None:
        service = self._service()
        self._action_bg.run(service.open_logs_folder, lambda _r: None, self._action_failed)
