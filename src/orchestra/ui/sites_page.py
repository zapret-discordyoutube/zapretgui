"""Страница «Сайты оркестратора»: все сайты, которые знает оркестратор, и действия по правой кнопке.

Отдельная страница меню (owner 2026-12-17: «сайты вынесем в отдельную боковую вкладку … не влезает в одно окно»):
таблица занимает всё окно, а главная страница «Оркестратор» — состояние и лента событий.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QAbstractItemView, QHeaderView, QStackedWidget, QVBoxLayout, QWidget

from ui.ui_activity import LiveTimer
from qfluentwidgets import Action, BreadcrumbBar, CaptionLabel, CardWidget, ComboBox, FluentIcon, InfoBar, RoundMenu, TableView

from orchestra.control import POOL_TITLES
from orchestra.native_events import site_label, site_name
from orchestra.ui.background import Background
from orchestra.ui.sites_model import SHORT_COLUMN_SAMPLES, SitesFilter, SitesModel
from orchestra.ui.fast_table import FastTableDelegate
from orchestra.ui.strategy_picker import StrategyPicker
from orchestra.ui.widgets import FindBar, bind_find, fit_to_viewport, fix_text_columns
from ui.accessibility import set_breadcrumb_accessibility
from ui.navigation.history import ScreenState
from ui.accessibility import set_control_accessibility
from ui.pages.base_page import BasePage
from app.ui_texts import tr as tr_catalog

DATA_REFRESH_MS = 4000


class OrchestraSitesPage(BasePage):
    def __init__(self, parent=None, *, orchestra_feature):
        super().__init__(
            "Сайты оркестратора",
            "Какую стратегию оркестратор выбрал для каждого сайта. Правой кнопкой — закрепить другую, снять закрепление, запретить, забыть сайт.",
            parent,
            title_key="page.orchestra_sites.title",
            subtitle_key="page.orchestra_sites.subtitle",
        )
        self._orchestra = orchestra_feature
        self._data_bg = Background()
        self._action_bg = Background()
        self._data_timer = LiveTimer(self, background_ms=30_000)
        self._data_timer.setInterval(DATA_REFRESH_MS)
        self._data_timer.timeout.connect(self._reload_data)
        self._build_ui()

    def _t(self, key: str, default: str) -> str:
        return tr_catalog(key, language=self._ui_language, default=default)

    def _build_ui(self) -> None:
        # «Сайты оркестратора › сайт»: choosing a strategy is a screen of its own with the full-height table
        self.breadcrumb = BreadcrumbBar(self)
        self.breadcrumb.currentItemChanged.connect(lambda key: self._show_main() if key == "main" else None)
        self.breadcrumb.setVisible(False)
        self.layout.addWidget(self.breadcrumb)
        self.stack = QStackedWidget(self)
        self.layout.addWidget(self.stack)
        self.main_view = QWidget(self.stack)
        main_layout = QVBoxLayout(self.main_view)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)
        self.stack.addWidget(self.main_view)
        self.picker = StrategyPicker(self.stack)
        self.picker.back.connect(self._show_main)
        self.picker.chosen.connect(self._picked)
        self.stack.addWidget(self.picker)
        self._picking = None
        root = self.main_view
        # no card title and hint: the page title and its subtitle already say it (owner 2026-12-17: empty space on top)
        card = CardWidget(root)
        box = QVBoxLayout(card)
        box.setContentsMargins(6, 4, 6, 6)
        box.setSpacing(6)
        # the search is hidden until Ctrl+F (owner 2026-12-17): the card holds only the table
        self.pool_combo = ComboBox()
        self.pool_combo.addItem("Все протоколы", userData="")
        for key, title in POOL_TITLES.items():
            self.pool_combo.addItem(title, userData=key)
        self.find_bar = FindBar("Найти сайт (Esc — закрыть)", root, extra=(self.pool_combo,))
        self.sites_search = self.find_bar.edit
        main_layout.addWidget(self.find_bar)
        bind_find(self, self.find_bar)
        self.sites_model = SitesModel(self)
        self.sites_filter = SitesFilter(self)
        self.sites_filter.setSourceModel(self.sites_model)
        self.sites_search.textChanged.connect(self.sites_filter.set_text)
        self.pool_combo.currentIndexChanged.connect(lambda *_: self.sites_filter.set_pool(self.pool_combo.currentData() or ""))
        self.sites = TableView(card)
        self.sites.setModel(self.sites_filter)
        self.sites.setItemDelegate(FastTableDelegate(self.sites, muted_columns=(1, 3, 5)))
        self.sites.setSortingEnabled(True)
        self.sites.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.sites.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.sites.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sites.verticalHeader().hide()
        # compact rows: more sites on one screen (owner 2026-12-17: «таблицы компактнее»)
        self.sites.verticalHeader().setDefaultSectionSize(28)
        # short columns (protocol, successes, state) get a fixed width of their longest text, the names share
        # the rest; no wrapping: "100% (3/3)" and "🔒 закреплена" stay on one line (22.0.0.5 wrapped and cut them)
        header = self.sites.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)  # программы, открывавшие сайт
        fix_text_columns(self.sites, SHORT_COLUMN_SAMPLES)
        self.sites.setWordWrap(False)
        self.sites.setMinimumHeight(380)
        self.sites.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sites.customContextMenuRequested.connect(self._sites_menu)
        set_control_accessibility(self.sites, name="Сайты оркестратора", description="Сайт, протокол, стратегия, успехи и состояние. Действия — по правой кнопке")
        box.addWidget(self.sites, 1)  # spare height goes to the table, not into gaps between the rows above
        self.sites_empty = CaptionLabel("Сайтов пока нет: оркестратор их запомнит, когда вы откроете их в браузере.", card)
        box.addWidget(self.sites_empty)
        main_layout.addWidget(card)

    # ---------------------------------------------------------------- lifecycle
    def on_page_activated(self) -> None:
        self._reload_data()
        self._data_timer.start()
        fit_to_viewport(self, self.sites, bottom=96)

    def on_page_hidden(self) -> None:
        self._data_timer.stop()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        fit_to_viewport(self, self.sites, bottom=96)

    def cleanup(self) -> None:
        self._data_timer.stop()
        for bg in (self._data_bg, self._action_bg):
            bg.close()
        super().cleanup()

    def _service(self):
        return self._orchestra.service()

    def show_site(self, host: str) -> None:
        """Opened from BlockCheck: the table filtered to this site."""
        self.pool_combo.setCurrentIndex(0)
        self.find_bar.open_bar()
        self.sites_search.setText(str(host or "").strip())

    # ---------------------------------------------------------------- data
    def _reload_data(self) -> None:
        # the window does no work here: the read, the comparing and the cell texts run in the background,
        # the window only applies a ready plan (owner 2026-12-17: «вынесем из потока интерфейса все»)
        service = self._service()
        last = getattr(self, "_data_version", None)
        snapshot = self.sites_model.snapshot()

        def read():
            version = service.version()
            if version == last:
                return version, None, None
            rows = service.sites()
            return version, SitesModel.plan(snapshot, rows), bool(rows)

        self._data_bg.run(read, self._apply_result)

    def _apply_result(self, result) -> None:
        version, plan, any_rows = result
        if plan is None:
            self._data_version = version
            return
        if self.sites_model.apply(plan):
            self._data_version = version
            self.sites_empty.setVisible(not any_rows)
        else:
            self._data_version = None  # the table changed meanwhile: plan again on the next tick

    def _apply_rows(self, rows) -> None:
        self.sites_model.set_rows(rows)
        self.sites_empty.setVisible(not rows)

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
            menu.addAction(Action(FluentIcon.REMOVE_FROM, f"Запретить {row.strategy}", triggered=lambda: self._act("ban", row)))
        for banned in row.banned:
            menu.addAction(Action(FluentIcon.ACCEPT, f"Разрешить {banned}", triggered=lambda _=False, sid=banned: self._act("unban", row, sid)))
        menu.addSeparator()
        menu.addAction(Action(FluentIcon.DELETE, "Забыть сайт (подобрать заново)", triggered=lambda: self._act("forget", row)))
        menu.addAction(Action(FluentIcon.REMOVE_FROM, "Не трогать сайт (белый список)", triggered=lambda: self._act("whitelist", row)))
        menu.addAction(Action(FluentIcon.COPY, "Копировать имя сайта", triggered=lambda: QGuiApplication.clipboard().setText(site_name(row.host))))
        menu.exec(self.sites.viewport().mapToGlobal(pos))

    def _choose_and_pin(self, row) -> None:
        service = self._service()
        self._action_bg.run(
            lambda: (service.pool_strategies(row.pool), service.strategy_stats(row.host, row.pool)),
            lambda data: self._show_pin_dialog(row, *data),
            self._action_failed,
        )

    def _show_pin_dialog(self, row, strategies, tried) -> None:
        self._picking = row
        self.picker.load(
            hint=f"Протокол {POOL_TITLES.get(row.pool, row.pool)}. Сверху — стратегии, которые уже пробовали для этого сайта. Двойной щелчок — закрепить.",
            strategies=strategies,
            tried=tried,
        )
        self._set_picking(True)

    def _picked(self, strategy: str) -> None:
        row = self._picking
        self._show_main()
        if row is not None:
            self._act("pin", row, strategy)

    def _show_main(self) -> None:
        self._set_picking(False)

    def _set_picking(self, picking: bool) -> None:
        self.stack.setCurrentWidget(self.picker if picking else self.main_view)
        self.breadcrumb.setVisible(picking)
        # the breadcrumb is the top line while choosing: the page title and text go away
        self.title_label.setVisible(not picking)
        if self.subtitle_label is not None:
            self.subtitle_label.setVisible(not picking)
        if picking and self._picking is not None:
            items = [("main", "Сайты оркестратора"), ("pick", f"{site_label(self._picking.host)} · {POOL_TITLES.get(self._picking.pool, self._picking.pool)}")]
            self.breadcrumb.blockSignals(True)
            try:
                self.breadcrumb.clear()
                for key, text in items:
                    self.breadcrumb.addItem(key, text)
                set_breadcrumb_accessibility(self.breadcrumb, tuple(text for _key, text in items))
            finally:
                self.breadcrumb.blockSignals(False)
            fit_to_viewport(self, self.picker.table, bottom=110)
        else:
            self._picking = None if not picking else self._picking
            fit_to_viewport(self, self.sites, bottom=96)
        self.navigation_screen_changed.emit()

    def navigation_screen(self) -> ScreenState:
        return ScreenState(key="pick", title="Выбор стратегии") if self.stack.currentWidget() is self.picker else ScreenState()

    def restore_navigation_screen(self, screen: ScreenState) -> bool:
        if not screen.key:
            self._show_main()
            return True
        return False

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
            "whitelist": lambda: service.whitelist_add(site_name(row.host)),
        }
        text = self._ACTION_TEXT[action].format(host=site_label(row.host), strategy=strategy)

        def done(restarted) -> None:
            suffix = " Оркестратор перезапущен." if restarted is True and action != "whitelist" else ""
            InfoBar.success("Готово", text + suffix, parent=self.window(), duration=2500)
            self._data_version = None
            self._reload_data()

        self._action_bg.run(calls[action], done, self._action_failed)

    def _action_failed(self, error: str) -> None:
        InfoBar.error("Не получилось", error, parent=self.window(), duration=5000)

