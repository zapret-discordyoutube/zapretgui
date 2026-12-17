"""Выбор стратегии оркестратора: выпадающий список стратегий пула вместо номера.

Стратегия встроенного оркестратора — это id из каталога (например fakemultisplit_midsld),
а не номер строки. Виджет ведёт себя как SpinBox старых страниц: value(), setValue(),
сигнал valueChanged, — чтобы ряды и формы страниц менялись минимально.
"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from qfluentwidgets import ComboBox

from ui.fluent_widgets import set_tooltip


class StrategyPicker(ComboBox):
    valueChanged = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._titles: dict[str, str] = {}
        self.setMinimumWidth(220)
        self.setMaxVisibleItems(16)
        self.currentIndexChanged.connect(self._emit_value)

    def set_strategies(self, strategies) -> None:
        """strategies: [(id, название)] в порядке пула."""
        current = self.value()
        blocked = self.blockSignals(True)
        try:
            self.clear()
            self._titles = {}
            for strategy_id, title in strategies or ():
                self._add(str(strategy_id), str(title or strategy_id))
            # another protocol has another pool : an id of the old pool must not stay selected
            if current and current in self._titles:
                self._select(current)
            elif self.count():
                self.setCurrentIndex(0)
        finally:
            self.blockSignals(blocked)
        self._update_tooltip()

    def _add(self, strategy_id: str, title: str) -> None:
        self._titles[strategy_id] = title
        self.addItem(strategy_id, userData=strategy_id)

    def _select(self, strategy_id: str) -> None:
        index = self.findData(strategy_id)
        if index < 0:
            # a strategy that left the catalog stays visible for the row that uses it
            self._add(strategy_id, strategy_id)
            index = self.findData(strategy_id)
        self.setCurrentIndex(index)

    def value(self) -> str:
        data = self.currentData()
        return str(data) if data else str(self.currentText() or "")

    def setValue(self, strategy_id) -> None:
        strategy_id = str(strategy_id or "")
        if not strategy_id:
            return
        self._select(strategy_id)
        self._update_tooltip()

    def title(self, strategy_id: str | None = None) -> str:
        sid = strategy_id if strategy_id is not None else self.value()
        return self._titles.get(sid, sid)

    def _emit_value(self, _index: int) -> None:
        self._update_tooltip()
        if not self.signalsBlocked():
            self.valueChanged.emit(self.value())

    def _update_tooltip(self) -> None:
        sid = self.value()
        title = self.title(sid)
        set_tooltip(self, f"{title}\n{sid}" if title and title != sid else sid)
