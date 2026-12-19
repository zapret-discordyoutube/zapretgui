# orchestra/ui/whitelist_page.py
"""Страница «Белый список» оркестратора (своя вкладка, владелец 2026-12-19).

- «Свои сайты» — сайты, которые оркестратор не трогает: трафик к ним всегда идёт без обхода.
- «Сети российских сервисов» — lists/ipset-ru-white.txt: новый сайт на этих сетях оркестратор сначала пробует
  без обхода, и только если так не открылся, подбирает стратегию. Список обновляется при каждой сборке программы.
  Здесь видно, сколько в нём сетей, откуда они, и можно проверить адрес или имя сайта.

Всё читается и пишется через orchestra.control в фоне.
"""

from __future__ import annotations

from PyQt6.QtWidgets import QHBoxLayout, QListWidgetItem
from qfluentwidgets import BodyLabel, CaptionLabel, FluentIcon, InfoBar, LineEdit, ListWidget, PushButton

from orchestra.ui.background import Background
from orchestra.ui.widgets import section_card
from ui.accessibility import set_control_accessibility
from ui.pages.base_page import BasePage
from app.ui_texts import tr as tr_catalog


def _count_text(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def summary_text(summary) -> str:
    """Сводка списка сетей одной фразой (её же проверяет тест)."""
    if not getattr(summary, "found", False):
        return "Списка сетей нет: он появится с обновлением программы."
    parts = [f"Сетей IPv4: {_count_text(summary.v4)}, IPv6: {_count_text(summary.v6)}"]
    if summary.updated:
        parts.append(f"обновлено {summary.updated}")
    return ", ".join(parts) + "."


def sources_text(summary) -> str:
    rows = [f"• {label} — {_count_text(count)}" for label, count in getattr(summary, "sources", []) or []]
    return "Откуда сети:\n" + "\n".join(rows) if rows else ""


def check_text(query: str, results: list[tuple[str, bool]]) -> str:
    if not results:
        return f"{query}: адрес не найден — проверьте, правильно ли написано."
    inside = [address for address, hit in results if hit]
    shown = ", ".join(address for address, _hit in results[:4]) + (" …" if len(results) > 4 else "")
    if inside:
        return f"{query} ({shown}): в сетях российских сервисов — новый сайт здесь сначала пробуется без обхода."
    return f"{query} ({shown}): не в этих сетях — оркестратор сразу подбирает стратегию обхода."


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
        card, box = section_card(self, self._t("page.orchestra_whitelist.section.sites", "Свои сайты"), FluentIcon.COMPLETED, "Сайты, которые оркестратор не трогает: трафик к ним всегда идёт без обхода. Пишите имя сайта, например example.com — поддомены тоже попадут.")
        row = QHBoxLayout()
        self.wl_input = LineEdit(card)
        self.wl_input.setPlaceholderText("example.com")
        self.wl_input.returnPressed.connect(self._wl_add)
        row.addWidget(self.wl_input, 1)
        self.wl_add_btn = PushButton(FluentIcon.ADD, "Добавить", card)
        self.wl_add_btn.clicked.connect(self._wl_add)
        row.addWidget(self.wl_add_btn)
        self.wl_remove_btn = PushButton(FluentIcon.DELETE, "Убрать выбранный", card)
        self.wl_remove_btn.clicked.connect(self._wl_remove)
        row.addWidget(self.wl_remove_btn)
        box.addLayout(row)
        self.wl_list = ListWidget(card)
        # a fixed height: an empty list must not stand as half a screen of blank space (22.0.0.5)
        self.wl_list.setFixedHeight(150)
        box.addWidget(self.wl_list)
        self.wl_system = CaptionLabel("", card)
        self.wl_system.setWordWrap(True)
        box.addWidget(self.wl_system)
        set_control_accessibility(self.wl_input, name="Сайт для белого списка оркестратора")
        self.layout.addWidget(card)

        card, box = section_card(self, self._t("page.orchestra_whitelist.section.networks", "Сети российских сервисов"), FluentIcon.GLOBE, "Сети Яндекса, VK, банков, магазинов, госсервисов и других сайтов из «белых списков» мобильных операторов. Новый сайт на этих сетях оркестратор сначала пробует открыть без обхода: российским сайтам обход не нужен и может им мешать. Не открылся — дальше обычный подбор стратегии. Список обновляется с каждой новой версией программы.")
        self.home_summary = BodyLabel("", card)
        self.home_summary.setWordWrap(True)
        box.addWidget(self.home_summary)
        self.home_sources = CaptionLabel("", card)
        self.home_sources.setWordWrap(True)
        box.addWidget(self.home_sources)
        row = QHBoxLayout()
        self.home_input = LineEdit(card)
        self.home_input.setPlaceholderText("Адрес или сайт: 77.88.55.88 или rutube.ru")
        self.home_input.returnPressed.connect(self._home_check)
        row.addWidget(self.home_input, 1)
        self.home_check_btn = PushButton(FluentIcon.SEARCH, "Проверить", card)
        self.home_check_btn.clicked.connect(self._home_check)
        row.addWidget(self.home_check_btn)
        box.addLayout(row)
        self.home_result = CaptionLabel("", card)
        self.home_result.setWordWrap(True)
        box.addWidget(self.home_result)
        set_control_accessibility(self.home_input, name="Адрес или сайт для проверки по сетям российских сервисов")
        self.layout.addWidget(card)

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
        if not settings.whitelist_user:
            self.wl_list.addItem(QListWidgetItem("Своих сайтов нет"))
        system = list(settings.whitelist_system)
        self.wl_system.setText("Служебные (не убираются): " + ", ".join(system[:8]) + (" …" if len(system) > 8 else "") + " — свои адреса компьютера и серверы модуля Telegram Proxy." if system else "")
        self.home_summary.setText(summary_text(home))
        self.home_sources.setText(sources_text(home))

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
        if not domain or " " in domain:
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
        self._check_bg.run(lambda: service.home_check(query), lambda results: self.home_result.setText(check_text(query, results)), self._failed)
