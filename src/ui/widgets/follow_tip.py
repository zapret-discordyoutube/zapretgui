"""Своя подсказка у курсора, которая идёт за мышью (владелец 2026-12-19).

Над строкой ленты оркестратора появлялись два окошка: белое системное (QTipLabel) и серое оформленное, которым его
подменял общий перехватчик (ui.native_tooltip_guard), — сначала белое, потом серое. Здесь одно своё окошко: оно
создаётся заранее (у него уже есть окно Windows, первый показ ничего не создаёт и не мигает), рисуется само, без
анимации появления и без тени-эффекта, и двигается вслед за курсором при каждом его движении.

Список, к которому подключена подсказка, помечен свойством OWN_TIP_PROPERTY: общий перехватчик его не трогает,
а системное окошко список не показывает (событие подсказки гасится здесь).
"""

from __future__ import annotations

from typing import Callable

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPainterPath
from PyQt6.QtWidgets import QAbstractItemView, QApplication, QWidget

OWN_TIP_PROPERTY = "zapret_own_tooltip"
SHOW_DELAY_MS = 350
OFFSET = QPoint(16, 22)
MAX_TEXT_WIDTH = 520
PAD_X, PAD_Y, RADIUS = 12, 9, 8


class FollowTip(QWidget):
    """Окошко подсказки: рисуется само, двигается за курсором."""

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        for attr in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                     Qt.WidgetAttribute.WA_TransparentForMouseEvents, Qt.WidgetAttribute.WA_NoSystemBackground):
            self.setAttribute(attr, True)
        self._lines: list[str] = []
        self._colors: dict[str, str] = {}
        self._dark = True
        self.create()  # окно Windows — сейчас, а не при первом показе

    def set_content(self, text: str, colors: dict[str, str], *, dark: bool) -> None:
        self._lines = [line for line in str(text or "").split("\n") if line.strip()]
        self._colors, self._dark = dict(colors or {}), bool(dark)
        self.resize(self._measure())
        self.update()

    def _fonts(self) -> tuple[QFont, QFont]:
        base = QFont(self.font())
        bold = QFont(base)
        bold.setBold(True)
        return bold, base

    def _wrapped(self) -> list[tuple[QFont, QRect, str]]:
        bold, base = self._fonts()
        out = []
        y = PAD_Y
        for i, line in enumerate(self._lines):
            font = bold if i == 0 else base
            rect = QFontMetrics(font).boundingRect(QRect(0, 0, MAX_TEXT_WIDTH, 10_000), int(Qt.TextFlag.TextWordWrap), line)
            out.append((font, QRect(PAD_X, y, rect.width(), rect.height()), line))
            y += rect.height() + 3
        return out

    def _measure(self):
        from PyQt6.QtCore import QSize

        parts = self._wrapped()
        if not parts:
            return QSize(1, 1)
        width = max(rect.width() for _f, rect, _t in parts) + 2 * PAD_X
        height = parts[-1][1].bottom() + 1 + PAD_Y
        return QSize(width, height)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg = QColor("#2b2f36" if self._dark else "#ffffff")
        bg.setAlpha(250)
        border = QColor(self._colors.get("fg", "#ddd"))
        border.setAlpha(40)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        painter.fillPath(path, bg)
        painter.setPen(border)
        painter.drawPath(path)
        fg = QColor(self._colors.get("fg", "#eee"))
        muted = QColor(self._colors.get("muted", "#999"))
        for i, (font, rect, text) in enumerate(self._wrapped()):
            painter.setFont(font)
            painter.setPen(fg if i < 2 else muted)
            painter.drawText(rect, int(Qt.TextFlag.TextWordWrap), text)
        painter.end()

    def follow(self, global_pos: QPoint) -> None:
        pos = global_pos + OFFSET
        screen = QApplication.screenAt(global_pos) or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            if pos.x() + self.width() > area.right():
                pos.setX(max(area.left(), global_pos.x() - self.width() - 8))
            if pos.y() + self.height() > area.bottom():
                pos.setY(max(area.top(), global_pos.y() - self.height() - 8))
        if self.pos() != pos:
            self.move(pos)


class FollowTipController(QObject):
    """Подсказка для строк списка: текст по строке под курсором, окошко идёт за мышью."""

    def __init__(self, view: QAbstractItemView, text_for: Callable, colors: Callable[[], dict], *, dark: Callable[[], bool]) -> None:
        super().__init__(view)
        self._view, self._text_for, self._colors, self._dark = view, text_for, colors, dark
        self._tip: FollowTip | None = None
        self._row = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SHOW_DELAY_MS)
        self._timer.timeout.connect(self._show_now)
        view.setProperty(OWN_TIP_PROPERTY, True)
        view.viewport().setProperty(OWN_TIP_PROPERTY, True)
        view.viewport().setMouseTracking(True)
        view.viewport().installEventFilter(self)

    def _tip_widget(self) -> FollowTip:
        if self._tip is None or sip.isdeleted(self._tip):
            self._tip = FollowTip()
        return self._tip

    def eventFilter(self, obj, event):  # noqa: N802
        kind = event.type()
        if kind == QEvent.Type.ToolTip:
            return True  # своя подсказка: системное окошко не показывается
        if kind == QEvent.Type.MouseMove:
            self._on_move(event.position().toPoint())
        elif kind in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel,
                      QEvent.Type.MouseButtonDblClick):
            self.hide()
        return False

    def _on_move(self, pos: QPoint) -> None:
        index = self._view.indexAt(pos)
        row = (index.row(), index.column()) if index.isValid() else None
        tip = self._tip
        if row != self._row:
            self._row = row
            self.hide(keep_row=True)
            if row is not None:
                self._timer.start()
            return
        if tip is not None and not sip.isdeleted(tip) and tip.isVisible():
            tip.follow(QCursor.pos())

    def _show_now(self) -> None:
        if self._row is None:
            return
        pos = self._view.viewport().mapFromGlobal(QCursor.pos())
        index = self._view.indexAt(pos)
        if not index.isValid() or (index.row(), index.column()) != self._row:
            return
        text = str(self._text_for(index) or "").strip()
        if not text:
            return
        tip = self._tip_widget()
        tip.set_content(text, self._colors(), dark=self._dark())
        tip.follow(QCursor.pos())
        tip.show()
        tip.raise_()

    def hide(self, *, keep_row: bool = False) -> None:
        self._timer.stop()
        if not keep_row:
            self._row = None
        if self._tip is not None and not sip.isdeleted(self._tip) and self._tip.isVisible():
            self._tip.hide()


def install_follow_tip(view: QAbstractItemView, text_for: Callable, colors: Callable[[], dict], *, dark: Callable[[], bool]) -> FollowTipController:
    return FollowTipController(view, text_for, colors, dark=dark)
