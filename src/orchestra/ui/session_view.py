"""Числа и график главной страницы оркестратора (orchestra.session_stats): плитки, последний час, сайты.

Владелец 2026-12-26: «больше статистики и красивой инфы, чтобы понятнее было». Всё рисуется здесь, считается не здесь.
Удачи на графике растут вверх, неудачи — вниз от общей черты: их не спутает и тот, кто не различает красный и зелёный.
"""

from __future__ import annotations

import time

from PyQt6.QtCore import QEvent, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath
from PyQt6.QtWidgets import QHBoxLayout, QLayout, QToolTip, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, FluentIcon, TitleLabel, isDarkTheme

from orchestra.session_stats import BAR_S, Bar, SessionView, SiteLine
from orchestra.ui.widgets import _icon_widget, section_card
from ui.accessibility import set_control_accessibility

__all__ = ["HourChart", "InfoTile", "SessionPanel", "SiteRows", "duration_text", "tiles_of"]

ROWS = 5
ROW_H = 25


def _ink(muted: bool = False) -> QColor:
    dark = isDarkTheme()
    if muted:
        return QColor("#9ca3af" if dark else "#6b7280")
    return QColor("#f3f4f6" if dark else "#111827")


def _good() -> QColor:
    return QColor("#16a34a" if isDarkTheme() else "#15803d")


def _bad() -> QColor:
    return QColor("#ef4444" if isDarkTheme() else "#dc2626")


def _soft() -> QColor:
    return QColor(255, 255, 255, 13) if isDarkTheme() else QColor(0, 0, 0, 10)


def duration_text(seconds: int) -> str:
    minutes = int(seconds) // 60
    if minutes < 1:
        return "меньше минуты"
    hours, rest = divmod(minutes, 60)
    if hours >= 24:
        return f"{hours // 24} д {hours % 24} ч"
    return f"{hours} ч {rest} мин" if hours else f"{rest} мин"


def tiles_of(view: SessionView, *, known: int, locked: int, provider: str) -> dict[str, tuple[str, str, str]]:
    """Плитка → (крупно, строка под ней, оттенок): слова здесь, чтобы их проверял тест без окна."""
    total = view.opened + view.failed
    share = ("—", "откройте любой сайт", "")
    if total:
        tone = "good" if view.percent >= 90 else "warn" if view.percent >= 70 else "bad"
        share = (f"{view.percent} %", f"удач {view.opened}, неудач {view.failed} за {duration_text(view.seconds)}", tone)
    answer = ("—", "ещё нечего измерить", "")
    if view.answer_ms:
        pace = ("это быстро", "good") if view.answer_ms <= 120 else ("это нормально", "") if view.answer_ms <= 350 else ("это медленно", "warn")
        answer = (f"{view.answer_ms} мс", *pace)
    sites = (str(known), f"со своей стратегией: {locked}", "")
    states = {
        "good": ("В порядке", "сайты без обхода открыты", "good"),
        "bad": ("Сбой", "сайты без обхода молчат", "bad"),
        "": ("—", "судить пока не по чему", ""),
    }
    return {"share": share, "answer": answer, "sites": sites, "provider": states.get(provider, states[""])}


class InfoTile(QWidget):
    """«[значок] 98 % / соединений удачно / удач 2635, неудач 67 за 1 ч 10 мин»."""

    def __init__(self, caption: str, icon, color: str, parent=None) -> None:
        super().__init__(parent)
        self._shown: tuple[str, str, str] | None = None
        self.caption_text = caption
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 8, 12, 8)
        box.setSpacing(1)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(_icon_widget(icon, color, 20, self), 0, Qt.AlignmentFlag.AlignVCenter)
        self.number = TitleLabel("—", self)
        top.addWidget(self.number, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        box.addLayout(top)
        self.caption = CaptionLabel(caption, self)
        box.addWidget(self.caption)
        self.detail = CaptionLabel("", self)
        self.detail.setTextColor(QColor("#6b7280"), QColor("#9ca3af"))
        self.detail.setMinimumWidth(1)
        self.caption.setMinimumWidth(1)
        box.addWidget(self.detail)

    def show_value(self, value: str, detail: str, tone: str) -> None:
        if (value, detail, tone) == self._shown:
            return
        self._shown = (value, detail, tone)
        self.number.setText(value)
        self._fit_text()
        self.setToolTip(f"{self.caption_text}: {value}\n{detail}")
        self.setAccessibleName(f"{self.caption_text}: {value}. {detail}")
        self.update()

    def _fit_text(self) -> None:
        room = max(20, self.width() - 26)
        for label, text in ((self.caption, self.caption_text), (self.detail, self._shown[1] if self._shown else "")):
            label.setText(label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit_text()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_soft())
        painter.drawRoundedRect(self.rect(), 6, 6)
        # состояние — полоской слева и словами; текст остаётся обычным
        tone = self._shown[2] if self._shown else ""
        color = {"good": _good(), "bad": _bad(), "warn": QColor("#d97706")}.get(tone)
        if color is not None:
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()), 6, 6)
            painter.setClipPath(path)
            painter.fillRect(QRectF(0, 0, 3, self.height()), color)


class ChartLegend(QWidget):
    """«▪ удачи ▪ неудачи» справа от заголовка графика."""

    WORDS = ("удачи", "неудачи")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        metrics = self.fontMetrics()
        self.setFixedSize(sum(metrics.horizontalAdvance(word) + 24 for word in self.WORDS), metrics.height())
        self.setAccessibleName("Вверх — удачи, вниз — неудачи")

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = 0.0
        for word, color in zip(self.WORDS, (_good(), _bad())):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(x, (self.height() - 8) / 2, 8, 8), 2, 2)
            painter.setPen(_ink(muted=True))
            width = painter.fontMetrics().horizontalAdvance(word) + 2
            painter.drawText(QRectF(x + 12, 0, width, self.height()), Qt.AlignmentFlag.AlignVCenter, word)
            x += width + 22


class HourChart(QWidget):
    """Последний час по две минуты: вверх — открылось, вниз — не открылось. Наведите — точные числа."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._bars: tuple[Bar, ...] = ()
        self._hover = -1
        self.setMouseTracking(True)
        self.setFixedHeight(ROWS * ROW_H)
        self.setMinimumWidth(180)
        set_control_accessibility(self, name="Соединения за последний час", description="Сколько соединений с сайтами открылось и не открылось")

    def set_bars(self, bars: tuple[Bar, ...]) -> None:
        if bars == self._bars:
            return
        self._bars = bars
        self.setAccessibleDescription(f"За час открылось {sum(b.opened for b in bars)}, не открылось {sum(b.failed for b in bars)}")
        self.update()

    def bar_text(self, index: int) -> str:
        bar = self._bars[index]
        since, until = (time.strftime("%H:%M", time.localtime(moment)) for moment in (bar.start, bar.start + BAR_S))
        return f"{since}–{until}\nоткрылось: {bar.opened}\nне открылось: {bar.failed}"

    def _index_at(self, x: float) -> int:
        if not self._bars:
            return -1
        return min(len(self._bars) - 1, max(0, int(x / max(1.0, self.width() / len(self._bars)))))

    def event(self, event):  # noqa: N802
        if event.type() == QEvent.Type.ToolTip and self._bars:
            QToolTip.showText(event.globalPos(), self.bar_text(self._index_at(event.pos().x())), self)
            return True
        return super().event(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        index = self._index_at(event.position().x())
        if index != self._hover:
            self._hover = index
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = -1
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        text_h = painter.fontMetrics().height()
        top, bottom = 2.0, self.height() - text_h - 4.0
        up, down = max((bar.opened for bar in self._bars), default=0), max((bar.failed for bar in self._bars), default=0)
        # неудачам — место по их числу, но не меньше шестой части: одна неудача должна быть видна
        below = 0.0 if not down else max(0.16, min(0.5, down / max(1, up + down)))
        middle = top + (bottom - top) * (1.0 - below)
        line = QColor(255, 255, 255, 40) if isDarkTheme() else QColor(0, 0, 0, 36)
        painter.fillRect(QRectF(0, middle, self.width(), 1), line)
        if self._bars:
            step = self.width() / len(self._bars)
            width = max(2.0, min(14.0, step - 2.0))
            for index, bar in enumerate(self._bars):
                x = index * step + (step - width) / 2
                if index == self._hover:
                    painter.fillRect(QRectF(index * step, top, step, bottom - top), _soft())
                painter.setPen(Qt.PenStyle.NoPen)
                if bar.opened:
                    self._column(painter, x, width, middle - 1, -max(2.0, (middle - top - 1) * bar.opened / up), _good())
                if bar.failed:
                    self._column(painter, x, width, middle + 2, max(2.0, (bottom - middle - 2) * bar.failed / down), _bad())
        painter.setPen(_ink(muted=True))
        box = QRectF(0, self.height() - text_h, self.width(), text_h)
        painter.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "час назад")
        painter.drawText(box, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "сейчас")
        if up:
            painter.drawText(QRectF(0, top, self.width(), text_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, str(up))

    @staticmethod
    def _column(painter: QPainter, x: float, width: float, base: float, height: float, color: QColor) -> None:
        """Скруглён только дальний от черты конец."""
        radius = min(3.0, width / 2, abs(height))
        path = QPainterPath()
        end = base + height
        turn = radius if height < 0 else -radius
        path.moveTo(x, base)
        path.lineTo(x, end + turn)
        path.quadTo(x, end, x + radius, end)
        path.lineTo(x + width - radius, end)
        path.quadTo(x + width, end, x + width, end + turn)
        path.lineTo(x + width, base)
        path.closeSubpath()
        painter.fillPath(path, color)


class SiteRows(QWidget):
    """Пять сайтов: имя, чем открыт, число. Полоса под строкой — доля от самого частого."""

    def __init__(self, *, troubled: bool, empty: str, parent=None) -> None:
        super().__init__(parent)
        self._troubled, self._empty = troubled, empty
        self._rows: tuple[SiteLine, ...] = ()
        self.setFixedHeight(ROWS * ROW_H)
        self.setMinimumWidth(200)
        set_control_accessibility(self, name="Сайты, которые не открываются" if troubled else "Сайты, которые открываются чаще всего", description=empty)

    def set_rows(self, rows: tuple[SiteLine, ...]) -> None:
        if rows == self._rows:
            return
        self._rows = rows
        self.setAccessibleDescription("; ".join(f"{row.host}: {self.note(row)}" for row in rows) or self._empty)
        self.update()

    def note(self, row: SiteLine) -> str:
        if self._troubled:
            return row.short
        return (f"{row.ms} мс · " if row.ms else "") + f"×{row.count}"

    def row_text(self, row: SiteLine) -> str:
        how = f"Неудач подряд: {row.count}. {row.why[:1].upper()}{row.why[1:]}" if self._troubled else (
            f"Открыт раз: {row.count}, {'с обходом' if row.bypass else 'без обхода'}" + (f", обычно ответ через {row.ms} мс" if row.ms else ""))
        return f"{row.host}\n{how}" + (f"\nПрограмма: {row.app}" if row.app else "")

    def event(self, event):  # noqa: N802
        if event.type() == QEvent.Type.ToolTip:
            index = event.pos().y() // ROW_H
            if 0 <= index < len(self._rows):
                QToolTip.showText(event.globalPos(), self.row_text(self._rows[index]), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        metrics = painter.fontMetrics()
        if not self._rows:
            painter.setPen(_ink(muted=True))
            painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self._empty)
            return
        most = max(row.count for row in self._rows)
        for index, row in enumerate(self._rows):
            area = QRectF(0, index * ROW_H, self.width(), ROW_H - 3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_soft())
            painter.drawRoundedRect(area, 4, 4)
            fill = QColor(_bad() if self._troubled else QColor("#3b82f6"))
            fill.setAlpha(56 if isDarkTheme() else 38)
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(0, area.top(), max(6.0, area.width() * row.count / most), area.height()), 4, 4)
            note = self.note(row)
            note_w = min(metrics.horizontalAdvance(note) + 2, int(self.width() * 0.55))
            painter.setPen(_ink(muted=True))
            painter.drawText(QRectF(self.width() - note_w - 8, area.top(), note_w, area.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             metrics.elidedText(note, Qt.TextElideMode.ElideRight, note_w))
            painter.setPen(_ink())
            name_w = max(20, self.width() - note_w - 26)
            painter.drawText(QRectF(8, area.top(), name_w, area.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             metrics.elidedText(row.host, Qt.TextElideMode.ElideMiddle, name_w))


class SessionPanel(QWidget):
    """Три карточки в ряд: последний час, чаще всего, не открываются. В узком окне средняя уходит первой."""

    NARROW = 760

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)  # иначе три карточки не дали бы окну сузиться до двух
        self.hour_card, box = section_card(self, "Последний час", FluentIcon.HISTORY, actions=(ChartLegend(),))
        self.chart = HourChart(self.hour_card)
        box.addWidget(self.chart)
        self.best_card, box = section_card(self, "Чаще всего", FluentIcon.HEART)
        self.best = SiteRows(troubled=False, empty="Откройте сайты в браузере, и они появятся здесь", parent=self.best_card)
        box.addWidget(self.best)
        self.bad_card, box = section_card(self, "Не открываются", FluentIcon.INFO)
        self.bad = SiteRows(troubled=True, empty="Таких сайтов сейчас нет: всё открывается", parent=self.bad_card)
        box.addWidget(self.bad)
        for card, stretch in ((self.hour_card, 4), (self.best_card, 3), (self.bad_card, 3)):
            row.addWidget(card, stretch)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(420, super().minimumSizeHint().height())

    def show_view(self, view: SessionView) -> None:
        self.chart.set_bars(view.bars)
        self.best.set_rows(view.favourites)
        self.bad.set_rows(view.troubled)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.best_card.setVisible(self.width() >= self.NARROW)
