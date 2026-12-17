"""A light cell painter for the orchestrator tables (sites, strategy picker).

The qfluentwidgets painter prepares a full style option, asks the model four times and lets the Qt style
draw every cell: with ~130 cells on screen a frame cost 13 ms of Python, and every hover change
repaints the whole view (owner 2026-12-17: «все еще виснет на большой таблице и лагает»). This one
keeps the fluent hover, selection and tooltips (it is a TableItemDelegate) but paints a cell with
one text lookup and one drawText; the colours are computed once per theme.
"""

from __future__ import annotations

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QPainter
from qfluentwidgets import TableItemDelegate, isDarkTheme, themeColor


class FastTableDelegate(TableItemDelegate):
    def __init__(self, parent, *, muted_columns=()) -> None:
        super().__init__(parent)
        self._muted = frozenset(muted_columns)
        self._dark = None
        self._palette = {}

    def _colors(self) -> dict:
        dark = isDarkTheme()
        if dark != self._dark:
            self._dark = dark
            base = 255 if dark else 0
            self._palette = {
                "fg": QColor(base, base, base, 230),
                "muted": QColor(base, base, base, 150),
                "hover": QColor(base, base, base, 12),
                "pressed": QColor(base, base, base, 8),
                "stripe": QColor(base, base, base, 5),
                "selected": QColor(base, base, base, 22),
            }
        return self._palette

    def paint(self, painter: QPainter, option, index) -> None:  # noqa: D401 - Qt API
        colors = self._colors()
        r = option.rect
        row = index.row()
        column = index.column()
        if row in self.selectedRows:
            painter.fillRect(r, colors["selected"])
            if column == 0:
                painter.fillRect(QRect(r.left() + 2, r.top() + 7, 3, max(2, r.height() - 14)), themeColor())
        elif row == self.pressedRow:
            painter.fillRect(r, colors["pressed"])
        elif row == self.hoverRow:
            painter.fillRect(r, colors["hover"])
        elif row % 2:
            painter.fillRect(r, colors["stripe"])
        text = index.data(Qt.ItemDataRole.DisplayRole)
        if not text:
            return
        painter.setPen(colors["muted"] if column in self._muted else colors["fg"])
        box = r.adjusted(12, 0, -8, 0)
        painter.drawText(box, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         option.fontMetrics.elidedText(str(text), Qt.TextElideMode.ElideRight, box.width()))
