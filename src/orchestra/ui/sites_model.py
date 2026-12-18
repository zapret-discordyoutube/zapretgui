"""Таблица сайтов оркестратора: модель Qt поверх строк OrchestraService.sites()."""

from __future__ import annotations

from dataclasses import dataclass, field

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt

from orchestra.control import POOL_TITLES, SiteRow
from orchestra.native_events import site_label

COLUMNS = ("Сайт", "Протокол", "Стратегия", "Успехи", "Состояние", "Программы")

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


def apps_text(apps: tuple[str, ...]) -> str:
    """«chrome.exe, discord.exe и ещё 2»: какие программы открывали сайт (владелец 2026-12-19)."""
    shown = ", ".join(apps[:3])
    return shown + (f" и ещё {len(apps) - 3}" if len(apps) > 3 else "") if apps else "—"


def _cells(row: SiteRow) -> tuple[str, str, str, str, str, str]:
    total = row.successes + row.failures
    return (
        site_label(row.host),  # rutracker.org#6 reads «rutracker.org (IPv6)»: IPv6 is learned apart
        POOL_TITLES.get(row.pool, row.pool.upper()),
        row.strategy or "—",
        f"{row.rate}% ({row.successes}/{total})" if total else "—",
        ("🔒 " if row.locked else "") + state_text(row),
        apps_text(row.apps),
    )


def _sort_keys(row: SiteRow) -> tuple:
    return (row.host, row.pool, row.strategy, row.rate, (not row.locked, not row.user_locked), row.apps)


@dataclass
class SitesPlan:
    """What a refresh changes in the table, worked out off the window's thread (SitesModel.plan).

    The window only applies it (SitesModel.apply): removing, repainting and appending rows that are
    already formatted (owner 2026-12-17: «интерфейс вообще не должен делать работу внутри себя»)."""

    generation: int
    reset: list | None = None                  # the first fill: (row, cells, keys) for every site
    removed: list = field(default_factory=list)   # runs (first, last) of old indexes, bottom first
    changed: list = field(default_factory=list)   # (index after removal, row, cells, keys)
    added: list = field(default_factory=list)     # (row, cells, keys) appended at the end

    @property
    def empty(self) -> bool:
        return self.reset is None and not (self.removed or self.changed or self.added)


class SitesModel(QAbstractTableModel):
    """Rows keyed by (site, protocol). A refresh changes the table in place: gone sites are removed,
    new ones appended, changed ones repainted with one signal; the model is reset only on the first
    fill. So a refresh keeps the selection and the scroll position and costs only what changed
    (owner 2026-12-17: «лагает при большой таблице … исправим архитектурно»).

    The comparing and the cell texts are made by plan() in the background; apply() in the window."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[SiteRow] = []
        self._cells: list[tuple[str, ...]] = []
        self._keys: list[tuple] = []
        self._generation = 0

    @staticmethod
    def _key(row: SiteRow) -> tuple[str, str]:
        return (row.host, row.pool)

    def snapshot(self) -> tuple[int, tuple[SiteRow, ...]]:
        """Taken in the window before a background read: the rows the plan compares against."""
        return self._generation, tuple(self._rows)

    @staticmethod
    def plan(snapshot: tuple[int, tuple[SiteRow, ...]], rows) -> SitesPlan:
        """Pure: safe to run in a background thread."""
        generation, old = snapshot
        rows = list(rows)
        made = lambda row: (row, _cells(row), _sort_keys(row))  # noqa: E731
        if not old:
            return SitesPlan(generation, reset=[made(row) for row in rows] if rows else None)
        fresh = {SitesModel._key(row): row for row in rows}
        plan = SitesPlan(generation)
        gone = [i for i, row in enumerate(old) if SitesModel._key(row) not in fresh]
        while gone:
            last = gone.pop()
            first = last
            while gone and gone[-1] == first - 1:
                first = gone.pop()
            plan.removed.append((first, last))
        kept = [row for row in old if SitesModel._key(row) in fresh]
        for i, row in enumerate(kept):
            new = fresh.pop(SitesModel._key(row))
            if new != row:
                plan.changed.append((i, *made(new)))
        plan.added = [made(row) for row in rows if SitesModel._key(row) in fresh]
        return plan

    def apply(self, plan: SitesPlan) -> bool:
        """In the window: only list edits and signals. False when the table changed since the snapshot."""
        if plan.generation != self._generation:
            return False
        if plan.empty:
            return True
        self._generation += 1
        if plan.reset is not None:
            self.beginResetModel()
            self._rows = [row for row, _c, _k in plan.reset]
            self._cells = [cells for _r, cells, _k in plan.reset]
            self._keys = [keys for _r, _c, keys in plan.reset]
            self.endResetModel()
            return True
        for first, last in plan.removed:
            self.beginRemoveRows(QModelIndex(), first, last)
            del self._rows[first:last + 1], self._cells[first:last + 1], self._keys[first:last + 1]
            self.endRemoveRows()
        if plan.changed:
            for i, row, cells, keys in plan.changed:
                self._rows[i], self._cells[i], self._keys[i] = row, cells, keys
            self.dataChanged.emit(self.index(plan.changed[0][0], 0), self.index(plan.changed[-1][0], len(COLUMNS) - 1))
        if plan.added:
            start = len(self._rows)
            self.beginInsertRows(QModelIndex(), start, start + len(plan.added) - 1)
            for row, cells, keys in plan.added:
                self._rows.append(row)
                self._cells.append(cells)
                self._keys.append(keys)
            self.endInsertRows()
        return True

    def set_rows(self, rows: list[SiteRow]) -> None:
        """Plan and apply at once (tests, a reload after a user action)."""
        self.apply(self.plan(self.snapshot(), rows))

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
        return not self._text or self._text in site_label(row.host).lower() or self._text in row.strategy.lower()
