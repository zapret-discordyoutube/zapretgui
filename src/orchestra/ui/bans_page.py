# orchestra/ui/bans_page.py
"""Страница «Запрещённые стратегии» оркестратора (своя вкладка, владелец 2026-12-22; раньше — карточка в настройках).

Список того, что человек сам запретил выбирать для сайта. Запрещают на странице «Сайты оркестратора» (правая кнопка по
строке), здесь запреты видны все вместе и снимаются — по одному или разом. Встроенных запретов нет.

Всё читается и пишется через orchestra.control в фоне.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QListWidgetItem
from qfluentwidgets import BodyLabel, FluentIcon, InfoBar, ListWidget, TransparentPushButton

from orchestra.control import POOL_TITLES
from orchestra.ui.background import Background
from orchestra.ui.widgets import section_card
from ui.accessibility import set_control_accessibility
from ui.fluent_dialog import MessageBox
from ui.pages.base_page import BasePage
from app.ui_texts import tr as tr_catalog

EMPTY_TEXT = "Запретов нет. Чтобы запретить стратегию, откройте «Сайты оркестратора» и нажмите на сайт правой кнопкой."


def ban_text(host: str, pool: str, strategy: str) -> str:
    return f"{host}   {POOL_TITLES.get(pool, pool)}   {strategy}"


class OrchestraBansPage(BasePage):
    def __init__(self, parent=None, *, orchestra_feature):
        super().__init__(
            "Запрещённые стратегии",
            "Какие стратегии вы запретили оркестратору выбирать и для каких сайтов.",
            parent,
            title_key="page.orchestra_bans.title",
            subtitle_key="page.orchestra_bans.subtitle",
        )
        self._orchestra = orchestra_feature
        self._load_bg = Background()
        self._action_bg = Background()
        self._build_ui()

    def _service(self):
        return self._orchestra.service()

    # ---------------------------------------------------------------- build
    def _build_ui(self) -> None:
        self.unban_btn = TransparentPushButton(FluentIcon.ACCEPT, "Разрешить выбранную", self)
        self.unban_btn.clicked.connect(self._unban)
        self.clear_bans_btn = TransparentPushButton(FluentIcon.BROOM, "Снять все", self)
        self.clear_bans_btn.clicked.connect(self._clear_bans)
        card, box = section_card(
            self,
            tr_catalog("page.orchestra_bans.section.list", language=self._ui_language, default="Мои запреты"),
            FluentIcon.REMOVE_FROM,
            "Эти стратегии оркестратор не выбирает для сайта. Встроенных запретов нет: на сайтах известных заблокированных "
            "сервисов (Discord, YouTube и другие из списков программы) «pass» — без обхода — просто пробуется последним.",
            actions=(self.unban_btn, self.clear_bans_btn),
        )
        self.bans_list = ListWidget(card)
        self.bans_list.setMinimumHeight(380)
        self.bans_list.itemSelectionChanged.connect(self._sync_buttons)
        box.addWidget(self.bans_list)
        self.bans_empty = BodyLabel(EMPTY_TEXT, card)
        self.bans_empty.setWordWrap(True)
        box.addWidget(self.bans_empty)
        set_control_accessibility(self.bans_list, name="Запрещённые стратегии оркестратора")
        self.layout.addWidget(card)
        self.layout.addStretch(1)
        self._apply([])

    # ---------------------------------------------------------------- data
    def showEvent(self, event) -> None:  # noqa: N802 - Qt
        super().showEvent(event)
        self._reload()

    def cleanup(self) -> None:
        self._load_bg.close()
        self._action_bg.close()
        super().cleanup()

    def _reload(self) -> None:
        self._load_bg.run(self._service().bans, self._apply, self._failed)

    def _apply(self, bans) -> None:
        self.bans_list.clear()
        for host, pool, strategy, _system in bans:
            item = QListWidgetItem(FluentIcon.REMOVE_FROM.icon(), ban_text(host, pool, strategy))
            item.setData(Qt.ItemDataRole.UserRole, (host, pool, strategy))
            self.bans_list.addItem(item)
        self.bans_list.setVisible(bool(bans))
        self.bans_empty.setVisible(not bans)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.unban_btn.setEnabled(bool(self.bans_list.selectedItems()))
        self.clear_bans_btn.setEnabled(self.bans_list.count() > 0)

    def _failed(self, error: str) -> None:
        InfoBar.error("Не получилось", error, parent=self.window(), duration=5000)

    def _done(self, text: str):
        def done(restarted) -> None:
            suffix = " Оркестратор перезапущен." if restarted is True else ""
            InfoBar.success("Готово", text + suffix, parent=self.window(), duration=2500)
            self._reload()
        return done

    # ---------------------------------------------------------------- actions
    def _unban(self) -> None:
        items = self.bans_list.selectedItems()
        if not items:
            return
        host, pool, strategy = items[0].data(Qt.ItemDataRole.UserRole)
        service = self._service()
        self._action_bg.run(lambda: service.unban(host, pool, strategy), self._done(f"{strategy} снова разрешена для {host}"), self._failed)

    def _clear_bans(self) -> None:
        if not self._confirm_clear(self.bans_list.count()):
            return
        self._action_bg.run(self._service().clear_bans, self._done("Все запреты сняты"), self._failed)

    def _confirm_clear(self, count: int) -> bool:
        box = MessageBox("Снять все запреты?", f"Запретов: {count}. Оркестратор снова сможет выбирать эти стратегии.", self.window())
        box.yesButton.setText("Да")
        box.cancelButton.setText("Отмена")
        return bool(box.exec())
