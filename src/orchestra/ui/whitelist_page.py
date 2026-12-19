# orchestra/ui/whitelist_page.py
"""Страница «Белый список» оркестратора (своя вкладка, владелец 2026-12-19).

- «Свои сайты» — сайты, которые оркестратор не трогает: трафик к ним всегда идёт без обхода.
- «Сети российских сервисов» — lists/ipset-ru-white.txt: новый сайт на этих сетях оркестратор сначала пробует
  без обхода, и только если так не открылся, подбирает стратегию. Список обновляется при каждой сборке программы.
  Здесь видно, сколько в нём сетей, откуда они, и можно проверить адрес или имя сайта.

Всё читается и пишется через orchestra.control в фоне.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QGridLayout, QHBoxLayout, QListWidgetItem, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    InfoBar,
    LineEdit,
    ListWidget,
    PrimaryPushButton,
    PushButton,
    SearchLineEdit,
    TransparentPushButton,
)

from orchestra.ui.background import Background
from orchestra.ui.widgets import StatTile, section_card
from ui.accessibility import set_control_accessibility
from ui.pages.base_page import BasePage
from app.ui_texts import tr as tr_catalog


def _count_text(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def summary_text(summary) -> str:
    """Сводка списка сетей одной фразой (подсказка у плиток; её же проверяет тест)."""
    if not getattr(summary, "found", False):
        return "Списка сетей нет: он появится с обновлением программы."
    parts = [f"Сетей IPv4: {_count_text(summary.v4)}, IPv6: {_count_text(summary.v6)}"]
    if summary.updated:
        parts.append(f"обновлено {summary.updated}")
    return ", ".join(parts) + "."


def source_groups(summary) -> list[tuple[str, int, str]]:
    """Источники для сетки «откуда сети»: (имя, сетей, подсказка). Несколько номеров AS одной компании (у VK их
    четыре) — одна строка; белый список операторов — первой."""
    groups: dict[str, list] = {}
    for label, count in getattr(summary, "sources", []) or []:
        label = str(label)
        if label.lower().startswith("белый список"):
            name, note = "Белые списки операторов", label
        else:
            name = label.split(" (", 1)[0].strip() or label
            note = label[len(name):].strip()
        entry = groups.setdefault(name, [0, []])
        entry[0] += int(count or 0)
        if note:
            entry[1].append(note.strip("() ") if not note.lower().startswith("белый") else note)
    rows = [(name, total, ", ".join(notes)) for name, (total, notes) in groups.items()]
    rows.sort(key=lambda row: (row[0] != "Белые списки операторов", -row[1]))
    return rows


def sources_text(summary) -> str:
    rows = source_groups(summary)
    return "Откуда сети: " + ", ".join(f"{name} — {_count_text(count)}" for name, count, _note in rows) if rows else ""


def check_text(query: str, results: list[tuple[str, bool]]) -> str:
    if not results:
        return f"{query}: адрес не найден — проверьте, правильно ли написано."
    inside = [address for address, hit in results if hit]
    shown = ", ".join(address for address, _hit in results[:4]) + (" …" if len(results) > 4 else "")
    if inside:
        return f"{query} ({shown}): в сетях российских сервисов — новый сайт здесь сначала пробуется без обхода."
    return f"{query} ({shown}): не в этих сетях — оркестратор сразу подбирает стратегию обхода."


def service_text(system: list[str]) -> str:
    """Служебные записи одной короткой строкой: свои адреса и серверы Telegram Proxy одним числом."""
    local = [name for name in system if name in ("localhost", "127.0.0.1")]
    relays = [name for name in system if name not in local]
    parts = list(local)
    if relays:
        parts.append(f"серверы Telegram Proxy ({len(relays)})")
    return ("Служебные, не убираются: " + ", ".join(parts) + ".") if parts else ""


class OrchestraWhitelistPage(BasePage):
    def __init__(self, parent=None, *, orchestra_feature):
        super().__init__(
            "Белый список",
            "Какие сайты оркестратор не трогает и на каких сетях он сначала пробует открыть сайт без обхода.",
            parent,
            title_key="page.orchestra_whitelist.title",
            subtitle_key="page.orchestra_whitelist.subtitle",
        )
        self._orchestra = orchestra_feature
        self._load_bg = Background()
        self._action_bg = Background()
        self._check_bg = Background()
        self._build_ui()

    def _service(self):
        return self._orchestra.service()

    def _t(self, key: str, default: str) -> str:
        return tr_catalog(key, language=self._ui_language, default=default)

    # ---------------------------------------------------------------- build
    def _build_ui(self) -> None:
        # ---- свои сайты
        self.wl_remove_btn = TransparentPushButton(FluentIcon.DELETE, "Убрать выбранный", self)
        self.wl_remove_btn.clicked.connect(self._wl_remove)
        card, box = section_card(
            self,
            self._t("page.orchestra_whitelist.section.sites", "Свои сайты"),
            FluentIcon.COMPLETED,
            "Оркестратор их не трогает: трафик идёт без обхода. Поддомены попадают тоже.",
            actions=(self.wl_remove_btn,),
        )
        row = QHBoxLayout()
        row.setSpacing(8)
        self.wl_input = LineEdit(card)
        self.wl_input.setPlaceholderText("example.com")
        self.wl_input.setClearButtonEnabled(True)
        self.wl_input.returnPressed.connect(self._wl_add)
        row.addWidget(self.wl_input, 1)
        self.wl_add_btn = PrimaryPushButton(FluentIcon.ADD, "Добавить", card)
        self.wl_add_btn.clicked.connect(self._wl_add)
        row.addWidget(self.wl_add_btn)
        box.addLayout(row)
        self.wl_list = ListWidget(card)
        self.wl_list.setFixedHeight(132)
        box.addWidget(self.wl_list)
        self.wl_empty = CaptionLabel("Своих сайтов пока нет — впишите имя сайта и нажмите «Добавить».", card)
        box.addWidget(self.wl_empty)
        self.wl_system = CaptionLabel("", card)
        self.wl_system.setWordWrap(True)
        box.addWidget(self.wl_system)
        set_control_accessibility(self.wl_input, name="Сайт для белого списка оркестратора")
        self.layout.addWidget(card)

        # ---- сети российских сервисов
        self.home_updated = CaptionLabel("", self)
        card, box = section_card(
            self,
            self._t("page.orchestra_whitelist.section.networks", "Сети российских сервисов"),
            FluentIcon.GLOBE,
            "Новый сайт на этих сетях оркестратор сначала пробует открыть без обхода: российским сайтам обход не нужен "
            "и может им мешать. Не открылся — дальше обычный подбор. Список обновляется с каждой версией программы.",
            actions=(self.home_updated,),
        )
        tiles = QHBoxLayout()
        tiles.setSpacing(8)
        self.home_tiles = {}
        for key, caption, icon in (
            ("v4", "сетей IPv4", FluentIcon.GLOBE),
            ("v6", "сетей IPv6", FluentIcon.IOT),
            ("sources", "источников", FluentIcon.LINK),
        ):
            tile = StatTile(caption, icon, "#3b9fd9", card)
            tiles.addWidget(tile, 1)
            self.home_tiles[key] = tile
        box.addLayout(tiles)
        self.home_sources = QWidget(card)
        self._sources_grid = QGridLayout(self.home_sources)
        self._sources_grid.setContentsMargins(4, 2, 4, 2)
        self._sources_grid.setHorizontalSpacing(24)
        self._sources_grid.setVerticalSpacing(2)
        box.addWidget(self.home_sources)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.home_input = SearchLineEdit(card)
        self.home_input.setPlaceholderText("Проверить адрес или сайт: 77.88.55.88 или rutube.ru")
        self.home_input.returnPressed.connect(self._home_check)
        self.home_input.searchSignal.connect(lambda _text: self._home_check())
        row.addWidget(self.home_input, 1)
        self.home_check_btn = PushButton(FluentIcon.SEARCH, "Проверить", card)
        self.home_check_btn.clicked.connect(self._home_check)
        row.addWidget(self.home_check_btn)
        box.addLayout(row)
        self.home_result = BodyLabel("", card)
        self.home_result.setWordWrap(True)
        self.home_result.hide()
        box.addWidget(self.home_result)
        set_control_accessibility(self.home_input, name="Адрес или сайт для проверки по сетям российских сервисов")
        self.layout.addWidget(card)
        # the cards keep their own height; the free space stays under them, not inside them
        self.layout.addStretch(1)

    def _fill_sources(self, home) -> None:
        while self._sources_grid.count():
            item = self._sources_grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        rows = source_groups(home)
        columns = 3
        for index, (name, count, note) in enumerate(rows):
            r, c = divmod(index, columns)
            label = BodyLabel(name, self.home_sources)
            number = CaptionLabel(_count_text(count), self.home_sources)
            number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if note:
                label.setToolTip(note)
                number.setToolTip(note)
            self._sources_grid.addWidget(label, r, c * 2)
            self._sources_grid.addWidget(number, r, c * 2 + 1)
        for c in range(columns):
            self._sources_grid.setColumnStretch(c * 2, 1)
        self.home_sources.setVisible(bool(rows))

    # ---------------------------------------------------------------- data
    def showEvent(self, event) -> None:  # noqa: N802 - Qt
        super().showEvent(event)
        self._reload()

    def _reload(self) -> None:
        service = self._service()
        self._load_bg.run(lambda: (service.settings(), service.home_summary()), self._apply, self._failed)

    def _apply(self, result) -> None:
        settings, home = result
        self.wl_list.clear()
        for domain in settings.whitelist_user:
            self.wl_list.addItem(QListWidgetItem(FluentIcon.GLOBE.icon(), domain))
        has_sites = bool(settings.whitelist_user)
        self.wl_list.setVisible(has_sites)
        self.wl_empty.setVisible(not has_sites)
        self.wl_remove_btn.setEnabled(has_sites)
        self.wl_system.setText(service_text(list(settings.whitelist_system)))
        self.home_tiles["v4"].set_value(home.v4)
        self.home_tiles["v6"].set_value(home.v6)
        self.home_tiles["sources"].set_value(len(source_groups(home)))
        self.home_updated.setText(f"обновлено {home.updated}" if home.updated else "")
        self.home_updated.setToolTip(summary_text(home))
        self._fill_sources(home)

    def _failed(self, error: str) -> None:
        InfoBar.error("Не получилось", error, parent=self.window(), duration=5000)

    # ---------------------------------------------------------------- actions
    def _wl_add(self) -> None:
        domain = self.wl_input.text().strip().lower()
        if not domain:
            return
        service = self._service()
        self.wl_input.clear()

        def done(added) -> None:
            if added:
                InfoBar.success("Готово", f"{domain} в белом списке", parent=self.window(), duration=2500)
                self._reload()
            else:
                InfoBar.warning("Уже есть", f"{domain} уже в белом списке", parent=self.window(), duration=2500)

        self._action_bg.run(lambda: service.whitelist_add(domain), done, self._failed)

    def _wl_remove(self) -> None:
        item = self.wl_list.currentItem()
        domain = item.text() if item is not None else ""
        if not domain:
            return
        service = self._service()

        def done(_result) -> None:
            InfoBar.success("Готово", f"{domain} убран из белого списка", parent=self.window(), duration=2500)
            self._reload()

        self._action_bg.run(lambda: service.whitelist_remove(domain), done, self._failed)

    def _home_check(self) -> None:
        query = self.home_input.text().strip()
        if not query:
            return
        service = self._service()
        self.home_result.setText("Проверяю…")
        self.home_result.show()
        self._check_bg.run(lambda: service.home_check(query), lambda results: self.home_result.setText(check_text(query, results)), self._failed)
