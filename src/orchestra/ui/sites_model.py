"""Таблица сайтов оркестратора: модель Qt поверх строк OrchestraService.sites()."""

from __future__ import annotations

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt

from orchestra.control import POOL_TITLES, SiteRow

COLUMNS = ("Сайт", "Протокол", "Стратегия", "Успехи", "Состояние")

# the longest texts of the short columns: their widths are fixed from these (no ResizeToContents)
STATE_TEXTS = ("закреплена вами", "закреплена", "ещё не пробовали", "подбирается")
SHORT_COLUMN_SAMPLES = {
    1: tuple(POOL_TITLES.values()) + ("UNKNOWN",),
    3: ("100% (99999/99999)",),
    4: tuple("🔒 " + text for text in STATE_TEXTS),
}


def state_text(row: SiteRow) -> str:
    if row.user_locked:
        return "закреплена вами"
    if row.locked:
        return "закреплена"
    if not row.strategy:
        return "ещё не пробовали"
    return "подбирается"


def _cells(row: SiteRow) -> tuple[str, str, str, str, str]:
    total = row.successes + row.failures
    return (
        row.host,
        POOL_TITLES.get(row.pool, row.pool.upper()),
        row.strategy or "—",
        f"{row.rate}% ({row.successes}/{total})" if total else "—",
        ("🔒 " if row.locked else "") + state_text(row),
    )


def _sort_keys(row: SiteRow) -> tuple:
    return (row.host, row.pool, row.strategy, row.rate, (not row.locked, not row.user_locked))


class SitesModel(QAbstractTableModel):
    """Rows keyed by (site, protocol). A refresh changes the table in place: gone sites are removed,
    new ones appended, changed ones repainted with one signal; the model is reset only on the first
    fill. So a refresh keeps the selection and the scroll position and costs only what changed
    (owner 2026-12-17: «лагает при большой таблице … исправим архитектурно»)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[SiteRow] = []
        self._cells: list[tuple[str, ...]] = []
        self._keys: list[tuple] = []

    @staticmethod
    def _key(row: SiteRow) -> tuple[str, str]:
        return (row.host, row.pool)

    def set_rows(self, rows: list[SiteRow]) -> None:
        rows = list(rows)
        if not self._rows:
            if rows:
                self.beginResetModel()
                self._rows = rows
                self._cells = [_cells(row) for row in rows]
                self._keys = [_sort_keys(row) for row in rows]
                self.endResetModel()
            return
        fresh = {self._key(row): row for row in rows}
        # 1. sites that are gone: remove them as runs from the bottom up, so indexes above stay valid
        gone = [i for i, row in enumerate(self._rows) if self._key(row) not in fresh]
        while gone:
            last = gone.pop()
            first = last
            while gone and gone[-1] == first - 1:
                first = gone.pop()
            self.beginRemoveRows(QModelIndex(), first, last)
            del self._rows[first:last + 1], self._cells[first:last + 1], self._keys[first:last + 1]
            self.endRemoveRows()
        # 2. sites still here: replace the changed ones, one dataChanged over the changed span
        lo = hi = -1
        for i, old in enumerate(self._rows):
            new = fresh.pop(self._key(old))
            if new != old:
                self._rows[i], self._cells[i], self._keys[i] = new, _cells(new), _sort_keys(new)
                lo = i if lo < 0 else lo
                hi = i
        if lo >= 0:
            self.dataChanged.emit(self.index(lo, 0), self.index(hi, len(COLUMNS) - 1))
        # 3. new sites: appended at the end (the view sorts them into place)
        if fresh:
            added = [row for row in rows if self._key(row) in fresh]
            start = len(self._rows)
            self.beginInsertRows(QModelIndex(), start, start + len(added) - 1)
            self._rows += added
            self._cells += [_cells(row) for row in added]
            self._keys += [_sort_keys(row) for row in added]
            self.endInsertRows()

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
        # the texts are made once per change of a row: painting only looks them up
        row = index.row()
        if not 0 <= row < len(self._rows):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self._cells[row][index.column()]
        if role == Qt.ItemDataRole.UserRole:
            return self._keys[row][index.column()]
        if role == Qt.ItemDataRole.ToolTipRole and index.column() == 2 and self._rows[row].banned:
            return "Запрещены для сайта: " + ", ".join(self._rows[row].banned)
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
