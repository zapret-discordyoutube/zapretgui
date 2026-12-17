"""Лента «Что происходит» как список с моделью: новые строки вставляются сверху, рисуются только видимые.

Раньше лента была таблицей HTML в TextBrowser и перерисовывалась целиком: 400 строк — 75 мс на каждое
обновление; вставка строк в таблицу документа — около секунды (Qt раскладывает всю таблицу заново).
Здесь вставка — одна операция модели, а делегат рисует строку сам: время, значок, сайт, протокол,
вердикт, стратегия, счёт, причина и мелкой второй строкой подробности соединения.
"""

from __future__ import annotations

from PyQt6.QtCore import QAbstractListModel, QModelIndex, QRect, QSize, QSortFilterProxyModel, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import QAbstractItemView, QStyle, QStyledItemDelegate
from qfluentwidgets import ListView

from orchestra.event_view import FeedLine, matches

FEED_MAX_ROWS = 2000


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
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole, Qt.ItemDataRole.ToolTipRole):
            return line.text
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
    """Рисует строку ленты колонками; ширины колонок одинаковы для всех строк."""

    def __init__(self, colors_provider, parent=None) -> None:
        super().__init__(parent)
        self._colors = colors_provider

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        fm = QFontMetrics(option.font)
        return QSize(400, fm.height() * 2 + 10)

    def paint(self, painter: QPainter, option, index) -> None:
        line: FeedLine = index.data(Qt.ItemDataRole.UserRole)
        if line is None:
            return
        colors = self._colors()
        painter.save()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor(colors.get("chip", "#333")))
        rect = option.rect.adjusted(8, 4, -8, -4)
        base = QFont(option.font)
        mono = QFont("Consolas")
        mono.setPointSizeF(base.pointSizeF() * 0.95 if base.pointSizeF() > 0 else 9)
        small = QFont(base)
        small.setPointSizeF(base.pointSizeF() * 0.85 if base.pointSizeF() > 0 else 8)
        fm = QFontMetrics(base)
        top = QRect(rect.left(), rect.top(), rect.width(), fm.height())
        tone = QColor(colors.get(line.tone, colors.get("fg", "#ddd")))
        muted = QColor(colors.get("muted", "#888"))
        fg = QColor(colors.get("fg", "#ddd"))
        x = top.left()

        def cell(text: str, width: int, color: QColor, font: QFont, *, bold: bool = False) -> None:
            nonlocal x
            f = QFont(font)
            f.setBold(bold)
            painter.setFont(f)
            painter.setPen(color)
            metrics = QFontMetrics(f)
            shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, width - 6) if width > 0 else text
            painter.drawText(QRect(x, top.top(), max(width, metrics.horizontalAdvance(shown) + 6), top.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, shown)
            x += width if width > 0 else metrics.horizontalAdvance(shown) + 6

        # first line: when, what, which site, protocol, verdict, strategy, counts
        unit = fm.horizontalAdvance("0")
        cell(line.stamp, unit * 9, muted, mono)
        cell(line.icon, unit * 2 + 4, tone, base, bold=True)
        cell(line.host, unit * 22, fg, base, bold=True)
        if line.pool_title:
            chip_w = fm.horizontalAdvance(line.pool_title) + 12
            painter.fillRect(QRect(x, top.top() + 1, chip_w, top.height() - 2), QColor(colors.get("chip", "#333")))
            painter.setPen(fg)
            painter.setFont(base)
            painter.drawText(QRect(x, top.top(), chip_w, top.height()), Qt.AlignmentFlag.AlignCenter, line.pool_title)
        x += unit * 13
        cell(line.word, unit * 15, tone, base)
        cell(line.counts, unit * 9, muted, mono)
        cell(line.strategy, max(0, top.right() - x), muted, mono)
        # second line under the site: why (the kind of block) and the connection details, the full width
        indent = unit * 9 + unit * 2 + 4
        second = QRect(rect.left() + indent, top.bottom() + 2, rect.width() - indent, rect.bottom() - top.bottom() - 2)
        x2 = second.left()
        if line.reason:
            painter.setFont(small)
            painter.setPen(fg)
            sm = QFontMetrics(small)
            shown = sm.elidedText(line.reason, Qt.TextElideMode.ElideRight, second.width())
            painter.drawText(QRect(x2, second.top(), second.width(), second.height()), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, shown)
            x2 += sm.horizontalAdvance(shown + "  ·  ")
        if line.details and x2 < second.right():
            painter.setFont(small)
            painter.setPen(muted)
            room = second.right() - x2
            painter.drawText(QRect(x2, second.top(), room, second.height()), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, QFontMetrics(small).elidedText(line.details, Qt.TextElideMode.ElideRight, room))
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
