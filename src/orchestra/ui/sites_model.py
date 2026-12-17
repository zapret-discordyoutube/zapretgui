"""Таблица сайтов оркестратора: модель Qt поверх строк OrchestraService.sites()."""

from __future__ import annotations

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt

from orchestra.control import POOL_TITLES, SiteRow

COLUMNS = ("Сайт", "Протокол", "Стратегия", "Успехи", "Состояние")


def state_text(row: SiteRow) -> str:
    if row.user_locked:
        return "закреплена вами"
    if row.locked:
        return "закреплена"
    if not row.strategy:
        return "ещё не пробовали"
    return "подбирается"


class SitesModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[SiteRow] = []

    def set_rows(self, rows: list[SiteRow]) -> None:
        """Same sites in the same order: only the changed rows are repainted (a reset rebuilt the whole
        table and lost the selection every refresh); otherwise the model is reset."""
        rows = list(rows)
        old = self._rows
        if len(old) == len(rows) and all((a.host, a.pool) == (b.host, b.pool) for a, b in zip(old, rows)):
            self._rows = rows
            last = self.columnCount() - 1
            for i, (a, b) in enumerate(zip(old, rows)):
                if a != b:
                    self.dataChanged.emit(self.index(i, 0), self.index(i, last))
            return
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def row_at(self, row: int) -> SiteRow | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal and 0 <= section < len(COLUMNS):
            return COLUMNS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        row = self.row_at(index.row())
        if row is None:
            return None
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return row.host
            if column == 1:
                return POOL_TITLES.get(row.pool, row.pool.upper())
            if column == 2:
                return row.strategy or "—"
            if column == 3:
                total = row.successes + row.failures
                return f"{row.rate}% ({row.successes}/{total})" if total else "—"
            if column == 4:
                return ("🔒 " if row.locked else "") + state_text(row)
        if role == Qt.ItemDataRole.UserRole:
            # sort keys
            return (row.host, row.pool, row.strategy, row.rate, (not row.locked, not row.user_locked))[column]
        if role == Qt.ItemDataRole.ToolTipRole and column == 2 and row.banned:
            return "Запрещены для сайта: " + ", ".join(row.banned)
        return None


class SitesFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""
        self._pool = ""
        self.setSortRole(Qt.ItemDataRole.UserRole)

    def set_text(self, text: str) -> None:
        self._text = str(text or "").strip().lower()
        self.invalidateFilter()

    def set_pool(self, pool: str) -> None:
        self._pool = str(pool or "")
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent) -> bool:  # noqa: N802
        row = self.sourceModel().row_at(source_row)
        if row is None:
            return False
        if self._pool and row.pool != self._pool:
            return False
        return not self._text or self._text in row.host or self._text in row.strategy.lower()
