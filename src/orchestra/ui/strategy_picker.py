"""Выбор стратегии для сайта — экраном на всю высоту страницы «Сайты оркестратора».

Раньше это было маленькое окно со списком (owner 2026-12-17: «таблицу нужно на полную открывать
когда меняешь стратегию через хлебную крошку»). Теперь — таблица: стратегия, название, успехи и
неудачи на этом сайте; сверху те, что уже пробовали здесь. Двойной щелчок или «Закрепить» — выбрать.
"""

from __future__ import annotations

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, pyqtSignal
from PyQt6.QtWidgets import QAbstractItemView, QHBoxLayout, QHeaderView, QVBoxLayout, QWidget
from orchestra.ui.fast_table import FastTableDelegate
from orchestra.ui.widgets import CARD_MARGINS, fix_text_columns
from qfluentwidgets import BodyLabel, CardWidget, FluentIcon, PrimaryPushButton, PushButton, SearchLineEdit, TableView

COLUMNS = ("Стратегия", "Название", "Успехи здесь", "Неудачи здесь")


class StrategyModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[tuple[str, str, int | None, int | None]] = []

    def set_items(self, strategies, tried) -> None:
        """strategies: [(id, name)] of the pool; tried: [(id, ok, fail)] on this site — they go first."""
        names = {sid: name for sid, name in strategies}
        rows, seen = [], set()
        for sid, ok, fail in tried:
            rows.append((sid, names.get(sid, ""), int(ok), int(fail)))
            seen.add(sid)
        rows += [(sid, name, None, None) for sid, name in strategies if sid not in seen]
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def strategy_at(self, row: int) -> str:
        return self._rows[row][0] if 0 <= row < len(self._rows) else ""

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal and 0 <= section < len(COLUMNS):
            return COLUMNS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self._rows):
            return None
        sid, name, ok, fail = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return (sid, "" if name in ("", sid) else name, "—" if ok is None else f"✓ {ok}", "—" if fail is None else f"✗ {fail}")[index.column()]
        if role == Qt.ItemDataRole.UserRole:
            return f"{sid} {name}".lower()
        return None


class _Filter(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._text = ""

    def set_text(self, text: str) -> None:
        self._text = str(text or "").strip().lower()
        self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent) -> bool:  # noqa: N802
        if not self._text:
            return True
        return self._text in (self.sourceModel().index(row, 0, parent).data(Qt.ItemDataRole.UserRole) or "")


class StrategyPicker(QWidget):
    chosen = pyqtSignal(str)
    back = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        card = CardWidget(self)
        box = QVBoxLayout(card)
        box.setContentsMargins(*CARD_MARGINS)
        box.setSpacing(8)
        head = QHBoxLayout()
        self.hint = BodyLabel("", card)
        self.hint.setWordWrap(True)
        head.addWidget(self.hint, 1)
        self.search = SearchLineEdit(card)
        self.search.setPlaceholderText("Найти стратегию")
        self.search.setFixedWidth(280)
        head.addWidget(self.search)
        box.addLayout(head)
        self.model = StrategyModel(self)
        self.filter = _Filter(self)
        self.filter.setSourceModel(self.model)
        self.search.textChanged.connect(self.filter.set_text)
        self.table = TableView(card)
        self.table.setModel(self.filter)
        self.table.setItemDelegate(FastTableDelegate(self.table, muted_columns=(1,)))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        # fixed widths of the longest counters: ResizeToContents measured every row of the pool
        fix_text_columns(self.table, {2: ("✓ 99999", "—"), 3: ("✗ 99999", "—")})
        self.table.doubleClicked.connect(lambda _index: self._pick())
        box.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.back_btn = PushButton(FluentIcon.LEFT_ARROW, "Назад", card)
        self.back_btn.clicked.connect(self.back.emit)
        row.addWidget(self.back_btn)
        self.pick_btn = PrimaryPushButton(FluentIcon.PIN, "Закрепить", card)
        self.pick_btn.clicked.connect(self._pick)
        row.addWidget(self.pick_btn)
        box.addLayout(row)
        layout.addWidget(card)

    def load(self, *, hint: str, strategies, tried) -> None:
        self.hint.setText(hint)
        self.search.clear()
        self.model.set_items(strategies, tried)
        if self.filter.rowCount():
            self.table.selectRow(0)
        self.search.setFocus()

    def _pick(self) -> None:
        index = self.table.currentIndex()
        if not index.isValid():
            return
        sid = self.model.strategy_at(self.filter.mapToSource(index).row())
        if sid:
            self.chosen.emit(sid)
