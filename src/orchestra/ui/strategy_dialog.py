"""Выбор стратегии для сайта: список стратегий пула с поиском; сначала те, что уже пробовали."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QListWidgetItem
from qfluentwidgets import BodyLabel, ListWidget, SearchLineEdit, SubtitleLabel

from ui.fluent_dialog import MessageBoxBase


class StrategyDialog(MessageBoxBase):
    """После accept: chosen — id выбранной стратегии."""

    def __init__(self, parent, *, title: str, hint: str, strategies, tried):
        if parent is not None and not parent.isWindow():
            parent = parent.window()
        super().__init__(parent)
        self.chosen = ""
        tried_map = {sid: (ok, fail) for sid, ok, fail in tried}
        self._items: list[tuple[str, str]] = []
        seen = set()
        for sid, ok, fail in tried:
            self._items.append((sid, f"{sid}   ✓{ok} ✗{fail}"))
            seen.add(sid)
        for sid, name in strategies:
            if sid not in seen:
                label = sid if name in ("", sid) else f"{sid}   — {name}"
                self._items.append((sid, label))
        self._tried = tried_map

        self.viewLayout.addWidget(SubtitleLabel(title, self.widget))
        self.viewLayout.addWidget(BodyLabel(hint, self.widget))
        self.search = SearchLineEdit(self.widget)
        self.search.setPlaceholderText("Найти стратегию")
        self.search.textChanged.connect(self._fill)
        self.viewLayout.addWidget(self.search)
        self.list = ListWidget(self.widget)
        self.list.setMinimumSize(560, 360)
        self.list.itemDoubleClicked.connect(lambda _item: self.yesButton.click())
        self.list.currentItemChanged.connect(lambda *_: self.yesButton.setEnabled(self.list.currentItem() is not None))
        self.viewLayout.addWidget(self.list)
        self.yesButton.setText("Выбрать")
        self.cancelButton.setText("Отмена")
        self.yesButton.setEnabled(False)
        self._fill("")

    def _fill(self, text: str) -> None:
        needle = str(text or "").strip().lower()
        self.list.clear()
        for sid, label in self._items:
            if needle and needle not in label.lower():
                continue
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, sid)
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def validate(self) -> bool:
        item = self.list.currentItem()
        if item is None:
            return False
        self.chosen = str(item.data(Qt.ItemDataRole.UserRole) or "")
        return bool(self.chosen)
