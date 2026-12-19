"""Лента «Что происходит» как список с моделью: новые строки вставляются сверху, рисуются только видимые.

Строка одна и короткая (owner 2026-12-17: «много текста, мусорно… вместо текста давай иконки»):
цветная полоска и иконка вердикта, время, сайт, протокол, стратегия, счёт и только у неудач —
короткая причина («обрыв 17 КБ», «тишина»). Полная причина с видом блокировки и подробности
соединения — во всплывающей подсказке.
"""

from __future__ import annotations

from PyQt6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, QSortFilterProxyModel, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import QAbstractItemView, QStyle, QStyledItemDelegate
from qfluentwidgets import FluentIcon, ListView

from orchestra.event_view import FeedLine, matches

FEED_MAX_ROWS = 2000

# the verdict as an icon instead of a word
_KIND_ICON = {
    "success": FluentIcon.ACCEPT,
    "fail": FluentIcon.CLOSE,
    "lock": FluentIcon.PIN,
    "unlock": FluentIcon.UNPIN,
    "dpi_changed": FluentIcon.SYNC,
    "reset": FluentIcon.DELETE,
    "choose": FluentIcon.RIGHT_ARROW,
}


def _tooltip(line: FeedLine) -> str:
    parts = [f"{line.host} · {line.pool_title} · {line.word}", line.strategy]
    if line.reason:
        parts.append(line.reason)
    if line.details:
        parts.append(line.details)
    return "\n".join(part for part in parts if part)


class FeedModel(QAbstractListModel):
    """Строки ленты, новые первыми."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[FeedLine] = []

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        line = self._rows[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return line.text
        if role == Qt.ItemDataRole.ToolTipRole:
            return _tooltip(line)
        if role == Qt.ItemDataRole.UserRole:
            return line
        return None

    def prepend(self, lines: list[FeedLine]) -> None:
        """Новые строки сверху (lines — от старой к новой); лишние снизу уходят."""
        if not lines:
            return
        fresh = list(reversed(lines))
        self.beginInsertRows(QModelIndex(), 0, len(fresh) - 1)
        self._rows[0:0] = fresh
        self.endInsertRows()
        if len(self._rows) > FEED_MAX_ROWS:
            self.beginRemoveRows(QModelIndex(), FEED_MAX_ROWS, len(self._rows) - 1)
            del self._rows[FEED_MAX_ROWS:]
            self.endRemoveRows()

    def clear(self) -> None:
        self.beginResetModel()
        self._rows = []
        self.endResetModel()

    def lines(self) -> list[FeedLine]:
        return list(self._rows)


class FeedFilter(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._text = ""
        self._important = False

    def set_filter(self, text: str, important: bool) -> None:
        self._text, self._important = str(text or ""), bool(important)
        self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:  # noqa: N802
        line = self.sourceModel().index(row, 0, parent).data(Qt.ItemDataRole.UserRole)
        return line is not None and matches(line, text=self._text, only_important=self._important)


class FeedDelegate(QStyledItemDelegate):
    """Одна строка: полоска, иконка, время, сайт, протокол, программа, стратегия, счёт, короткая причина."""

    def __init__(self, colors_provider, parent=None) -> None:
        super().__init__(parent)
        self._colors = colors_provider
        self._icons: dict[tuple, object] = {}
        self.hover_row = -1
        self.pressed_row = -1
        self.selected_rows: set[int] = set()

    # the fluent ListView calls these on its delegate (22.0.0.10 crashed on hover without them)
    def setHoverRow(self, row: int) -> None:  # noqa: N802
        self.hover_row = int(row)

    def setPressedRow(self, row: int) -> None:  # noqa: N802
        self.pressed_row = int(row)

    def setSelectedRows(self, indexes) -> None:  # noqa: N802
        self.selected_rows = {index.row() for index in indexes}

    def setCheckedColor(self, light, dark) -> None:  # noqa: N802
        pass

    def _hover_level(self, index) -> float:
        from ui.widgets.row_hover_motion import row_hover_motion

        motion = row_hover_motion(self.parent()) if self.parent() is not None else None
        level = motion.hover_level(index) if motion is not None else None
        if level is None:
            return 1.0 if index.row() == self.hover_row else 0.0
        return float(level)

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(400, QFontMetrics(option.font).height() + 10)

    def _widths(self, metrics: QFontMetrics) -> tuple[int, int]:
        key = metrics.height(), metrics.horizontalAdvance("0")
        if getattr(self, "_widths_key", None) != key:
            from orchestra.control import POOL_TITLES

            titles = list(POOL_TITLES.values()) + ["UDP (прочее)", "TCP (прочее)"]
            self._widths_key = key
            self._widths_val = (max(metrics.horizontalAdvance(t) for t in titles) + 12 + 10,
                                metrics.horizontalAdvance("✓ 9999  ✗ 999") + 10)
        return self._widths_val

    def _icon(self, kind: str, color: str):
        key = (kind, color)
        if key not in self._icons:
            icon = _KIND_ICON.get(kind)
            self._icons[key] = icon.icon(color=QColor(color)) if icon is not None else None
        return self._icons[key]

    def paint(self, painter: QPainter, option, index) -> None:
        line: FeedLine = index.data(Qt.ItemDataRole.UserRole)
        if line is None:
            return
        colors = self._colors()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # the chip and the stripes are the text colour made transparent: they suit any theme
        # (the theme's hover colour was solid black on Windows in 22.0.0.10)
        chip = QColor(colors.get("fg", "#ddd"))
        chip.setAlpha(34)
        r = option.rect
        # one soft tint that follows the mouse (ui.widgets.row_hover_motion), the selected row in the same tint: the
        # list's own selection flashed white and then grey when a row was opened (owner 2026-12-19)
        level = self._hover_level(index)
        if option.state & QStyle.StateFlag.State_Selected:
            level = max(level, 0.6)
        base_alpha = 10 if index.row() % 2 else 0
        alpha = round(base_alpha + (26 - base_alpha) * level)
        if alpha:
            tint = QColor(colors.get("fg", "#ddd"))
            tint.setAlpha(alpha)
            painter.fillRect(r, tint)
        tone_hex = colors.get(line.tone, colors.get("fg", "#ddd"))
        tone, muted, fg = QColor(tone_hex), QColor(colors.get("muted", "#888")), QColor(colors.get("fg", "#ddd"))
        bar = QColor(tone)
        bar.setAlpha(190)
        painter.fillRect(QRect(r.left(), r.top() + 4, 3, r.height() - 8), bar)

        base = QFont(option.font)
        fm = QFontMetrics(base)
        small = QFont(base)
        small.setPointSizeF(base.pointSizeF() * 0.88 if base.pointSizeF() > 0 else 8)
        sm = QFontMetrics(small)
        h = r.height()
        x = r.left() + 10

        def text(value: str, width: int, color: QColor, font: QFont, *, bold: bool = False, right: bool = False) -> None:
            nonlocal x
            f = QFont(font)
            f.setBold(bold)
            painter.setFont(f)
            painter.setPen(color)
            metrics = QFontMetrics(f)
            shown = metrics.elidedText(value, Qt.TextElideMode.ElideRight, max(0, width - 8))
            align = (Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
            painter.drawText(QRect(x, r.top(), max(0, width - 8), h), align, shown)
            x += width

        unit = fm.horizontalAdvance("0")
        text(line.stamp, sm.horizontalAdvance("00:00:00") + 12, muted, small)
        icon = self._icon(line.kind, tone_hex)
        size = min(16, h - 8)
        if icon is not None:
            icon.paint(painter, QRect(x, r.top() + (h - size) // 2, size, size))
        x += size + 10
        text(line.host, unit * 22, fg, base, bold=True)
        # the protocol column fits the longest protocol name («UDP (прочее)» ran over the strategy) and the
        # counts column fits "✓ 9999 ✗ 999" (22.0.0.13 cut "✓ 202 …"); measured once per font
        chip_col, counts_w = self._widths(sm)
        if line.pool_title:
            chip_w = sm.horizontalAdvance(line.pool_title) + 12
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(chip)
            painter.drawRoundedRect(QRectF(x, r.top() + (h - sm.height() - 4) / 2, chip_w, sm.height() + 4), 4, 4)
            painter.setFont(small)
            painter.setPen(fg)
            painter.drawText(QRect(x, r.top(), chip_w, h), Qt.AlignmentFlag.AlignCenter, line.pool_title)
        x += chip_col
        # which program asked for the site: a browser, a game, Discord (owner 2026-12-19)
        text(line.app, unit * 13, muted, small)
        right_w = unit * 16
        strategy_w = max(0, r.right() - x - right_w - counts_w)
        text(line.strategy, strategy_w, muted, small)
        text(line.counts, counts_w, muted, small)
        if line.short:
            text(line.short, right_w, tone, small, right=True)
        painter.restore()


class FeedView(ListView):
    """Список ленты: модель, фильтр и делегат вместе."""

    def __init__(self, colors_provider, parent=None) -> None:
        super().__init__(parent)
        self.feed_model = FeedModel(self)
        self.feed_filter = FeedFilter(self)
        self.feed_filter.setSourceModel(self.feed_model)
        self.setModel(self.feed_filter)
        self.setItemDelegate(FeedDelegate(colors_provider, self))
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # the hover follows the mouse smoothly; no focus frame on a clicked row
        from ui.widgets.row_hover_motion import attach_row_hover_motion

        attach_row_hover_motion(self)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # своя подсказка за мышью вместо системной: та показывалась белой, потом серой (владелец 2026-12-19)
        from qfluentwidgets import isDarkTheme

        from ui.widgets.follow_tip import install_follow_tip

        self._follow_tip = install_follow_tip(
            self, lambda index: index.data(Qt.ItemDataRole.ToolTipRole), colors_provider, dark=isDarkTheme
        )

    def add_lines(self, lines: list[FeedLine]) -> None:
        bar = self.verticalScrollBar()
        reading_older = bar.value() > 0
        before = bar.maximum()
        self.feed_model.prepend(lines)
        if reading_older:
            # someone reads older lines: new ones above do not move what is on the screen
            bar.setValue(bar.value() + (bar.maximum() - before))

    def set_filter(self, text: str, important: bool) -> None:
        self.feed_filter.set_filter(text, important)

    def shown_count(self) -> int:
        return self.feed_filter.rowCount()
