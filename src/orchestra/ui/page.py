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
from PyQt6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from ui.ui_activity import LiveTimer
from qfluentwidgets import (
    BodyLabel,
    SubtitleLabel,
    BreadcrumbBar,
    CaptionLabel,
    CardWidget,
    CheckBox,
    FluentIcon,
    InfoBar,
    ListWidget,
    PushButton,
    StrongBodyLabel,
    PrimaryPushButton,
)

from config.urls import ORCHESTRA_INFO_URL
from log.log import log
from orchestra.event_view import feed_line
from orchestra.status import Status, facts_from, status_of
from orchestra.ui.background import Background
from orchestra.ui.feed_view import FeedView
from orchestra.ui.session_view import InfoTile, SessionPanel, tiles_of
from orchestra.ui.widgets import ActivityStrip, FindBar, bind_find, fit_to_viewport, section_card
from ui.pulsing_dot import PulsingDot
from ui.accessibility import set_breadcrumb_accessibility, set_control_accessibility
from ui.navigation.history import ScreenState
from ui.pages.base_page import BasePage
from ui.widgets.title_help_link import add_title_help_link
from app.ui_texts import tr as tr_catalog

# the feed and the state are redrawn at most once a second (twice before; the engine batches events)
EVENTS_POLL_MS = 1000
DATA_REFRESH_MS = 4000

# states in which the engine is running: the dot beats
_BEATING = frozenset({Status.WAITING, Status.LEARNING, Status.WORKING, Status.RELEARNING, Status.PROVIDER})

_STATUS_COLORS = {
    Status.STOPPED: "#8a8a8a",
    Status.FAILED: "#e5484d",
    Status.WAITING: "#3b82f6",
    Status.LEARNING: "#f59e0b",
    Status.WORKING: "#22c55e",
    Status.RELEARNING: "#f97316",
    Status.PROVIDER: "#f97316",
}


def _card(parent, title: str, icon=None, actions=()) -> tuple[CardWidget, QVBoxLayout]:
    return section_card(parent, title, icon, actions=actions)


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
        # the shared start/stop switch of the program (winws_runtime.launch_control): the same one as on «Управление Zapret 2» and in the tray
        self._launch_control = launch_control
        self._data_bg = Background()
        self._action_bg = Background()
        self._logs_bg = Background()
        self._events_bg = Background()
        self._event_seq = 0
        self._locked_sites = 0
        self._known_sites = 0
        self._screen = self.SCREEN_MAIN
        self._open_log_id = ""

        # лента и статус — только пока на окно смотрят: позади других окон раз в 10 с, свёрнутое — стоит
        self._events_timer = LiveTimer(self, background_ms=10_000)
        self._events_timer.setInterval(EVENTS_POLL_MS)
        self._events_timer.timeout.connect(self._poll_events)
        self._data_timer = LiveTimer(self, background_ms=30_000)
        self._data_timer.setInterval(DATA_REFRESH_MS)
        self._data_timer.timeout.connect(self._reload_data)

        self._build_ui()

    def _t(self, key: str, default: str) -> str:
        return tr_catalog(key, language=self._ui_language, default=default)

    # ---------------------------------------------------------------- build
    def _build_ui(self) -> None:
        # the wiki article, in the title row as on BlockCheck and «Редактор hosts»; it opens through the entry page (Google Script)
        self._title_header, self.help_button = add_title_help_link(
            self,
            ORCHESTRA_INFO_URL,
            text=self._t("page.orchestra.button.what_is_it", "Что такое оркестратор?"),
            tooltip=self._t("page.orchestra.button.what_is_it.tooltip", "Открыть статью: что делает оркестратор и как им пользоваться"),
            description="Открывает в браузере статью вики об оркестраторе: как он подбирает стратегии и что показывает эта страница.",
        )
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
        layout.setSpacing(10)

        # состояние: the dot, the state word, the badger and the buttons are the card's title row
        card, box = _card(root, "", None)
        card.setAccessibleName(self._t("page.orchestra.section.status", "Состояние"))
        self.status_card = card
        row = QHBoxLayout()
        # the same beating dot as on «Управление Zapret 2»: it beats while the orchestrator runs
        self.status_dot = PulsingDot(card, size=22)
        self.status_title = SubtitleLabel("—", card)
        row.addWidget(self.status_dot)
        row.addWidget(self.status_title)
        # the honey badger and the last minute of work as a live strip (owner 2026-12-18: the walking badger
        # among circled site letters was «некрасиво очень»)
        self.badger = ActivityStrip(card)
        row.addWidget(self.badger, 1)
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
        # главные числа словами: всё ли открывается, быстро ли, сколько выучено и в порядке ли сам провайдер
        tiles = QHBoxLayout()
        tiles.setSpacing(8)
        self._tiles = {}
        for key, caption, icon, color in (
            ("share", "соединений с сайтами удались", FluentIcon.ACCEPT, "#22c55e"),
            ("answer", "сайты отвечают через", FluentIcon.STOP_WATCH, "#60a5fa"),
            ("sites", "сайтов знает", FluentIcon.GLOBE, "#a78bfa"),
            ("provider", "связь у провайдера", FluentIcon.WIFI, "#f59e0b"),
        ):
            tile = InfoTile(caption, icon, color, card)
            tiles.addWidget(tile, 1)
            self._tiles[key] = tile
        box.addLayout(tiles)
        layout.addWidget(card)

        # что было за последний час и с какими сайтами (владелец 2026-12-26: «больше статистики … чтобы понятнее было»)
        self.session = SessionPanel(root)
        layout.addWidget(self.session)

        # лента событий
        # the search is hidden until Ctrl+F; «Только важное» and «Копировать» sit in the title row
        self.feed_important = CheckBox("Только важное")
        self.feed_important.stateChanged.connect(lambda *_: self._render_feed())
        self.feed_copy = PushButton(FluentIcon.COPY, "Копировать")
        self.feed_copy.clicked.connect(self._copy_feed)
        card, box = _card(root, self._t("page.orchestra.section.feed", "Что происходит"), FluentIcon.MESSAGE,
                          actions=(self.feed_important, self.feed_copy))
        self.find_bar = FindBar("Сайт или стратегия (Esc — закрыть)", card)
        self.feed_search = self.find_bar.edit
        self.feed_search.textChanged.connect(self._render_feed)
        box.addWidget(self.find_bar)
        bind_find(self, self.find_bar)
        # a list with a model: new events are inserted on top, only visible rows are drawn (ui/feed_view)
        self.feed = FeedView(self._colors, card)
        set_control_accessibility(self.feed, name="Лента событий оркестратора", description="Закрепления, успехи и неудачи стратегий по сайтам, новые сверху")
        self.feed_empty = CaptionLabel("", card)
        self.feed_empty.setWordWrap(True)
        box.addWidget(self.feed_empty)
        self.feed.attach_menu(self._service, self._tell_feed_action)
        box.addWidget(self.feed, 1)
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
        # the log is the same fast list as the live feed (an HTML table of a 700 KB log took seconds)
        self.log_head = CaptionLabel("Выберите журнал в списке", card)
        self.log_head.setWordWrap(True)
        box.addWidget(self.log_head)
        self.log_view = FeedView(self._colors, card)
        self.log_view.attach_menu(self._service, self._tell_feed_action)
        set_control_accessibility(self.log_view, name="Журнал запуска оркестратора", description="События выбранного запуска, новые сверху")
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
        self._fit()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        # «Что происходит» takes the rest of the window (owner 2026-12-17), the opened log as well
        if self._screen == self.SCREEN_HISTORY:
            fit_to_viewport(self, self.log_view, bottom=60, minimum=320)
        else:
            fit_to_viewport(self, self.feed, bottom=60)

    def on_page_hidden(self) -> None:
        self._events_timer.stop()
        self._data_timer.stop()

    def cleanup(self) -> None:
        self._events_timer.stop()
        self._data_timer.stop()
        for bg in (self._data_bg, self._action_bg, self._logs_bg, self._events_bg):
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

    def _tell_feed_action(self, ok: bool, text: str) -> None:
        (InfoBar.success if ok else InfoBar.error)("Готово" if ok else "Не получилось", text, parent=self.window(), duration=2500 if ok else 5000)

    # ---------------------------------------------------------------- events and status
    def _colors(self) -> dict[str, str]:
        # explicit colours per theme: the tokens gave dark text on the dark theme in 22.0.0.12
        from qfluentwidgets import isDarkTheme

        if isDarkTheme():
            return {"good": "#4ade80", "bad": "#f87171", "warn": "#fbbf24", "muted": "#9ca3af", "fg": "#f3f4f6", "chip": "#3f4650"}
        return {"good": "#15803d", "bad": "#dc2626", "warn": "#b45309", "muted": "#6b7280", "fg": "#111827", "chip": "#e5e7eb"}

    def _poll_events(self) -> None:
        """New events are read and turned into feed lines in the background; the window only inserts
        the ready lines (owner 2026-12-17: «интерфейс вообще не должен делать работу внутри себя»)."""
        runner = self._runner()
        if runner is None:
            return
        self._render_status(runner)
        if getattr(self, "_events_busy", False):
            return
        self._events_busy = True
        since = self._event_seq
        colors = self._colors()

        def read():
            seq, events = runner.events_since(since)
            reset = seq < since  # a new session started: its events are counted from 1 again
            if reset:
                seq, events = runner.events_since(0)
            lines = [line for line in (feed_line(event, colors) for event in events) if line is not None]
            return seq, reset, lines, events, runner.session_stats().view()

        def failed(_error) -> None:
            self._events_busy = False

        self._events_bg.run(read, self._apply_events, failed)

    def _apply_events(self, result) -> None:
        self._events_busy = False
        try:
            self._apply_events_now(*result)
        except RuntimeError:
            pass  # the page was closed while the background read: nothing to show

    def _apply_events_now(self, seq, reset, lines, events, session) -> None:
        self._session_view = session
        self.session.show_view(session)
        self._render_tiles()
        if reset:
            self.feed.feed_model.clear()
        self._event_seq = seq
        if lines:
            self.feed.add_lines(lines)
            self._render_feed_empty()
        if events:
            self.badger.on_events(events[-12:])

    def _render_feed(self, *_args) -> None:
        """The search or «Только важное» changed: the filter is applied to the list."""
        self.feed.set_filter(self.feed_search.text(), self.feed_important.isChecked())
        self._render_feed_empty()

    def _render_feed_empty(self) -> None:
        if self.feed.shown_count():
            self.feed_empty.setVisible(False)
            return
        total = self.feed.feed_model.rowCount()
        self.feed_empty.setText("Событий пока нет. Откройте сайт в браузере — здесь появится, какая стратегия сработала." if not total else "Нет событий под этот фильтр.")
        self.feed_empty.setVisible(True)

    def _render_status(self, runner) -> None:
        view = status_of(facts_from(runner, locked_sites=self._locked_sites, now=time.time()))
        if view == getattr(self, "_shown_state", None):
            self._render_launch_button()
            return  # nothing changed: no restyling and relabelling every tick
        self._shown_state = view
        color = _STATUS_COLORS.get(view.status, "#888")
        self.status_dot.set_color(color)
        self.badger.set_state(view.status.value)
        if view.status in _BEATING:
            self.status_dot.start_pulse()
        else:
            self.status_dot.stop_pulse()
        self.status_title.setStyleSheet(f"color: {color};")
        self.status_title.setText(view.title)
        self.status_detail.setText(view.detail)
        set_control_accessibility(self.status_title, name=f"Состояние оркестратора: {view.title}", description=view.detail)
        self._render_launch_button()

    def _render_tiles(self) -> None:
        runner = self._runner()
        session = getattr(self, "_session_view", None)
        if runner is None or session is None:
            return
        state = runner.provider_state() if runner.is_running() else ""
        for key, shown in tiles_of(session, known=self._known_sites, locked=self._locked_sites, provider=state).items():
            self._tiles[key].show_value(*shown)

    def _render_launch_button(self) -> None:
        control = self._launch_control
        if control is None:
            return
        from winws_runtime.launch_control import toggle_action_for_phase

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
        QGuiApplication.clipboard().setText("\n".join(line.text for line in reversed(self.feed.feed_model.lines())))
        InfoBar.success("Скопировано", "Лента событий в буфере обмена", parent=self.window(), duration=1500)

    # ---------------------------------------------------------------- numbers
    def _reload_data(self) -> None:
        service = self._service()
        last = getattr(self, "_data_version", None)

        def read():
            version = service.version()
            # the database did not change: no reads at all (they ran every 4 s before)
            return (version, None) if version == last else (version, service.overview())

        self._data_bg.run(read, self._apply_data)

    def _apply_data(self, result) -> None:
        version, overview = result
        self._data_version = version
        if overview is None:
            return
        self._locked_sites = overview.locked
        self._known_sites = overview.sites
        self._render_tiles()
        runner = self._runner()
        if runner is not None:
            self._render_status(runner)

    # ---------------------------------------------------------------- history screen
    def _set_screen(self, screen: str, *, log_id: str = "") -> None:
        self._screen = screen
        self._open_log_id = log_id
        history = screen == self.SCREEN_HISTORY
        self.stack.setCurrentWidget(self.history_view if history else self.main_view)
        self.breadcrumb.setVisible(history)
        # on the history screen the breadcrumb is the top line: the big page title and its text go away
        self._title_header.setVisible(not history)
        if self.subtitle_label is not None:
            self.subtitle_label.setVisible(not history)
        self._rebuild_breadcrumb()
        if history:
            self._reload_logs()
        self._fit()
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
            self.log_view.feed_model.clear()
            self._set_screen(self.SCREEN_HISTORY)
        else:
            self._rebuild_breadcrumb()

    def _open_history(self) -> None:
        self._set_screen(self.SCREEN_HISTORY)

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
            self.log_head.setText("Журналов пока нет: они появятся после первого запуска оркестратора.")

    def _open_log(self, log_id) -> None:
        if not log_id:
            return
        service = self._service()
        self._open_log_id = str(log_id)
        self._rebuild_breadcrumb()
        colors = self._colors()

        def parse():
            # off the UI thread: reading and parsing a big log
            from orchestra.event_view import log_lines

            return log_lines(service.log_text(str(log_id)) or "", colors)

        self.log_head.setText("Открываю журнал…")
        self.log_view.feed_model.clear()
        self._logs_bg.run(parse, self._show_log, self._action_failed)

    def _show_log(self, parsed) -> None:
        head, lines = parsed
        self.log_head.setText("\n".join(head[-12:]) if head else ("Журнал пуст" if not lines else ""))
        self.log_head.setVisible(bool(self.log_head.text()))
        self.log_view.add_lines(lines)

    def _delete_selected_log(self) -> None:
        item = self.logs_list.currentItem()
        if item is None:
            return
        service = self._service()
        log_id = str(item.data(Qt.ItemDataRole.UserRole))
        self._logs_bg.run(lambda: service.delete_log(log_id), lambda ok: (self.log_view.feed_model.clear(), self._reload_logs()) if ok else self._action_failed("Текущий журнал удалить нельзя"), self._action_failed)

    def _clear_logs(self) -> None:
        service = self._service()
        self._logs_bg.run(service.clear_logs, lambda _n: (self.log_view.feed_model.clear(), self._reload_logs()), self._action_failed)

    def _action_failed(self, error: str) -> None:
        InfoBar.error("Не получилось", error, parent=self.window(), duration=5000)

    def _open_logs_folder(self) -> None:
        service = self._service()
        self._action_bg.run(service.open_logs_folder, lambda _r: None, self._action_failed)
