"""Small widgets of the orchestrator pages: a card header with an icon, a number tile that counts up.

Animations follow the program's switch of light animations (Appearance → «Живые анимации»,
ui.animation_policy.are_live_animations_enabled): with it off the number is set at once.
"""

from __future__ import annotations

import math

from PyQt6.QtCore import QEasingCurve, QObject, QPoint, Qt, QTimer, QVariantAnimation
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, CardWidget, IconWidget, SearchLineEdit, StrongBodyLabel, TitleLabel, TransparentToolButton, FluentIcon

from ui.animation_policy import are_live_animations_enabled

COUNT_MS = 650


def _icon_widget(icon, color: str | None, size: int, parent) -> IconWidget:
    shown = icon.colored(QColor(color), QColor(color)) if color else icon
    widget = IconWidget(shown, parent)
    widget.setFixedSize(size, size)
    return widget


# thin card frames (owner 2026-12-17: «слишком толстые рамки»): 20x16 inner margins and cards inside cards
# made a wide grey frame around every list
CARD_MARGINS = (14, 10, 14, 10)
CARD_SPACING = 8


def section_card(parent, title: str, icon=None, hint: str = "", actions=()) -> tuple[CardWidget, QVBoxLayout]:
    """A card with «[icon] Title [actions]» on top and an optional grey hint under it.

    The actions (a checkbox, a button) sit at the right end of the title row instead of a row of their own;
    with no title and no actions there is no title row at all."""
    card = CardWidget(parent)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(*CARD_MARGINS)
    layout.setSpacing(CARD_SPACING)
    if title or actions:
        header = QHBoxLayout()
        header.setSpacing(8)
        if icon is not None and title:
            header.addWidget(_icon_widget(icon, None, 16, card), 0, Qt.AlignmentFlag.AlignVCenter)
        if title:
            header.addWidget(StrongBodyLabel(title, card), 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch(1)
        for widget in actions:
            widget.setParent(card)
            header.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)
    if title:
        card.setAccessibleName(title)
    if hint:
        label = CaptionLabel(hint, card)
        label.setWordWrap(True)
        layout.addWidget(label)
    return card, layout


class StatTile(QWidget):
    """«[icon] 16 / сайтов знает»: when the number grows it counts up to the new value.

    A soft rounded backing, not a card with its own border inside the card (owner 2026-12-17: thick frames)."""

    def __init__(self, caption: str, icon, color: str, parent=None) -> None:
        super().__init__(parent)
        self._value = 0
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 6, 12, 6)
        box.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.icon = _icon_widget(icon, color, 20, self)
        top.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.number = TitleLabel("0", self)
        top.addWidget(self.number, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        box.addLayout(top)
        self.caption = CaptionLabel(caption, self)
        box.addWidget(self.caption)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(COUNT_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda value: self.number.setText(str(int(value))))
        self.setAccessibleName(f"{caption}: 0")

    def value(self) -> int:
        return self._value

    def paintEvent(self, event):  # noqa: N802
        from PyQt6.QtGui import QPainter
        from qfluentwidgets import isDarkTheme

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 13) if isDarkTheme() else QColor(0, 0, 0, 10))
        painter.drawRoundedRect(self.rect(), 6, 6)

    def set_value(self, value: int) -> None:
        value = max(0, int(value))
        if value == self._value:
            return
        start, self._value = self._value, value
        self.setAccessibleName(f"{self.caption.text()}: {value}")
        self._anim.stop()
        if value > start and self.isVisible() and are_live_animations_enabled():
            self._anim.setStartValue(start)
            self._anim.setEndValue(value)
            self._anim.start()
        else:
            self.number.setText(str(value))


def fix_text_columns(table, samples: dict[int, tuple[str, ...]], *, padding: int = 32) -> None:
    """Short columns get a fixed width that fits their longest possible text, measured once.

    Not ResizeToContents (owner 2026-12-17: «лагает при большой таблице»): that mode re-measures the
    text of every row on every change and re-sort — 1.8 s of a frozen window per refresh with 800
    sites; with fixed widths the same refresh takes about 8 ms.
    """
    from PyQt6.QtWidgets import QHeaderView

    header = table.horizontalHeader()
    cells = table.fontMetrics()
    titles = header.fontMetrics()
    model = table.model()
    for column, texts in samples.items():
        title = model.headerData(column, Qt.Orientation.Horizontal) if model is not None else ""
        width = max([cells.horizontalAdvance(str(text)) for text in texts] + [titles.horizontalAdvance(str(title or "")) + 12])
        header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(column, width + padding)


def fit_to_viewport(page, widget, *, bottom: int = 40, minimum: int = 260) -> None:
    """Make ``widget`` reach the bottom of the visible page (the feed, the sites table, a log):
    the window shows one big list instead of a small box with empty space under it."""

    def apply() -> None:
        try:
            if not widget.isVisible():
                return
            top = widget.mapTo(page.content, QPoint(0, 0)).y()
            height = page.viewport().height() - top - bottom
            widget.setFixedHeight(max(minimum, height))
        except RuntimeError:
            pass  # the page is being destroyed

    QTimer.singleShot(0, apply)


class FindBar(CardWidget):
    """A search strip hidden until Ctrl+F (owner 2026-12-17: «скроем поиск … по Ctrl+F будет выезжать»).

    Esc or the cross hides it and clears the text; extra widgets (a protocol filter) sit next to the field.
    """

    def __init__(self, placeholder: str, parent=None, extra=()) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 6, 6)
        row.setSpacing(8)
        self.edit = SearchLineEdit(self)
        self.edit.setPlaceholderText(placeholder)
        row.addWidget(self.edit, 1)
        for widget in extra:
            widget.setParent(self)
            row.addWidget(widget)
        close = TransparentToolButton(FluentIcon.CLOSE, self)
        close.setToolTip("Закрыть поиск (Esc)")
        close.clicked.connect(self.close_bar)
        row.addWidget(close)
        self.edit.installEventFilter(self)
        self.setVisible(False)

    def open_bar(self) -> None:
        self.setVisible(True)
        self.edit.setFocus()
        self.edit.selectAll()

    def close_bar(self) -> None:
        self.edit.clear()
        self.setVisible(False)

    def eventFilter(self, watched, event):  # noqa: N802
        from PyQt6.QtCore import QEvent

        if watched is getattr(self, "edit", None) and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.close_bar()
            return True
        return super().eventFilter(watched, event)


class _VisibleOnly(QObject):
    """Turns a window-wide shortcut on only while its page is shown."""

    def __init__(self, page, shortcut) -> None:
        super().__init__(page)
        self._shortcut = shortcut
        shortcut.setEnabled(page.isVisible())
        page.installEventFilter(self)

    def eventFilter(self, watched, event):  # noqa: N802
        from PyQt6.QtCore import QEvent

        if event.type() == QEvent.Type.Show:
            self._shortcut.setEnabled(True)
        elif event.type() == QEvent.Type.Hide:
            self._shortcut.setEnabled(False)
        return False


def bind_find(page, bar: FindBar) -> None:
    """Ctrl+F opens the bar wherever the focus is in the window, while this page is the one shown.

    A page-wide shortcut fired only with the focus inside the page; after a click in the sidebar the
    focus stays there and Ctrl+F did nothing (win10 e2e 2026-12-18). The same pattern as the preset
    editor: a window shortcut, also on an ambiguous press, acting only for the visible page."""
    from PyQt6.QtGui import QKeySequence, QShortcut

    shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), page)
    shortcut.setContext(Qt.ShortcutContext.WindowShortcut)

    def open_if_shown() -> None:
        if page.isVisible() and bar.parentWidget() is not None and bar.parentWidget().isVisible():
            bar.open_bar()

    shortcut.activated.connect(open_if_shown)
    shortcut.activatedAmbiguously.connect(open_if_shown)
    page._find_shortcut = shortcut
    page._find_shortcut_guard = _VisibleOnly(page, shortcut)


class ActivityStrip(QWidget):
    """The orchestrator's live strip on the state card (owner 2026-12-18: the walking badger among circled site
    letters on a dashed line was «некрасиво очень»).

    The honey badger sits at the left and only breathes, blinks and shows the mood of the state. To its right
    the last minute of work flows from right to left as thin rounded bars, one per second: successes rise green
    above a soft centre line, failures hang red below it, a lock lights its second amber. The bars fade toward
    the past, the newest second glows at the right edge. With nothing happening the line just breathes.

    Cheap: one 30 fps timer runs only while the strip is visible and the program's live animations are on;
    otherwise the strip repaints once a second.
    """

    SECONDS = 60
    FRAME_MS = 33

    def __init__(self, parent=None, *, size: int = 40) -> None:
        super().__init__(parent)
        import time as _time
        from collections import deque

        from ui.widgets.fun.badger import DrawnBadger

        self._clock = _time.monotonic
        self.setFixedHeight(int(size * 1.35))
        self.setMinimumWidth(size * 5)
        self.badger = DrawnBadger(self, size=size)
        self._state = "waiting"
        # (second, successes, failures, locks), the newest last
        self._buckets: deque = deque(maxlen=self.SECONDS + 2)
        self._scale = 3.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)

    # ---- from the page --------------------------------------------------------------------------------
    def set_state(self, state: str) -> None:
        from ui.widgets.fun.mascot import MOOD_ALARM, MOOD_BUSY, MOOD_HAPPY, MOOD_IDLE, MOOD_SAD

        self._state = str(state)
        mood = {"learning": MOOD_BUSY, "relearning": MOOD_BUSY, "working": MOOD_HAPPY, "waiting": MOOD_IDLE,
                "stopped": MOOD_SAD, "failed": MOOD_ALARM, "provider": MOOD_ALARM}.get(self._state, MOOD_IDLE)
        self.badger.set_mood(mood)
        self._restart_timer()
        self.update()

    def on_events(self, events) -> None:
        """New engine events: each success, failure and lock goes into the bar of its second."""
        now = int(self._clock())
        for event in events:
            kind = str(event.get("ev") or "")
            if kind not in ("success", "fail", "lock"):
                continue
            if not self._buckets or self._buckets[-1][0] != now:
                self._buckets.append([now, 0, 0, 0])
            bucket = self._buckets[-1]
            bucket[{"success": 1, "fail": 2, "lock": 3}[kind]] += 1
        if events and self.badger is not None and are_live_animations_enabled():
            # a short look at the news: the paw goes up and back
            self.badger.set_scene_pose(0.3, 18.0, 0.6)
            QTimer.singleShot(220, lambda: self.badger.set_scene_pose(0.0, 0.0, 0.0))
        self.update()

    def buckets(self) -> list[tuple[int, int, int, int]]:
        return [tuple(item) for item in self._buckets]

    # ---- inner workings -------------------------------------------------------------------------------
    def _live(self) -> bool:
        return are_live_animations_enabled() and self.isVisible()

    def _restart_timer(self) -> None:
        if not self.isVisible():
            self._timer.stop()
            return
        self._timer.start(self.FRAME_MS if self._live() else 1000)

    def _place(self) -> None:
        self.badger.move(0, max(0, self.height() - self.badger.height()))

    # ---- Qt -------------------------------------------------------------------------------------------
    def paintEvent(self, event):  # noqa: N802
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QLinearGradient, QPainter, QPen
        from qfluentwidgets import isDarkTheme

        dark = isDarkTheme()
        good = QColor("#4ade80" if dark else "#16a34a")
        bad = QColor("#f87171" if dark else "#dc2626")
        warn = QColor("#fbbf24" if dark else "#d97706")
        stopped = self._state in ("stopped", "failed")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        left = self.badger.width() + 12
        right = self.width() - 6
        if right - left < 40:
            painter.end()
            return
        mid = self.height() / 2.0 + 2
        half = self.height() / 2.0 - 6
        now = self._clock()
        sec = int(now)
        frac = now - sec if self._live() else 0.0
        step = (right - left) / float(self.SECONDS)
        bar = max(2.0, step * 0.58)
        # the centre line breathes softly while the orchestrator runs
        base = QColor(255, 255, 255, 34) if dark else QColor(0, 0, 0, 30)
        if not stopped and self._live():
            base.setAlpha(int(base.alpha() * (0.75 + 0.25 * math.sin(now * 2.2))))
        painter.setPen(QPen(base, 1.0))
        painter.drawLine(int(left), int(mid), int(right), int(mid))
        window = [item for item in self._buckets if sec - item[0] <= self.SECONDS]
        peak = max([max(item[1] + item[3], item[2]) for item in window] + [1])
        # the scale follows the peak smoothly, so one busy second does not flatten the rest at once
        self._scale += (max(3.0, float(peak)) - self._scale) * 0.15
        painter.setPen(Qt.PenStyle.NoPen)
        for item in window:
            age = (sec - item[0]) + frac
            x = right - step * (age + 0.5)
            if x < left:
                continue
            fade = max(0.18, 1.0 - age / self.SECONDS)
            if stopped:
                fade *= 0.35
            ups = item[1] + item[3]
            if ups:
                h = max(3.0, half * min(1.0, ups / self._scale))
                color = QColor(warn if item[3] else good)
                top = QColor(color)
                top.setAlphaF(fade)
                low = QColor(color)
                low.setAlphaF(fade * 0.35)
                gradient = QLinearGradient(0, mid - h, 0, mid)
                gradient.setColorAt(0.0, top)
                gradient.setColorAt(1.0, low)
                painter.setBrush(gradient)
                painter.drawRoundedRect(QRectF(x - bar / 2, mid - h - 1, bar, h), bar / 2, bar / 2)
            if item[2]:
                h = max(3.0, half * min(1.0, item[2] / self._scale))
                top = QColor(bad)
                top.setAlphaF(fade * 0.35)
                low = QColor(bad)
                low.setAlphaF(fade)
                gradient = QLinearGradient(0, mid, 0, mid + h)
                gradient.setColorAt(0.0, top)
                gradient.setColorAt(1.0, low)
                painter.setBrush(gradient)
                painter.drawRoundedRect(QRectF(x - bar / 2, mid + 1, bar, h), bar / 2, bar / 2)
        # «now»: a small glowing dot at the right end of the line
        if not stopped:
            glow = QColor(good if self._state == "working" else warn)
            pulse = 0.5 + 0.5 * math.sin(now * 3.0) if self._live() else 1.0
            halo = QColor(glow)
            halo.setAlphaF(0.18 + 0.12 * pulse)
            painter.setBrush(halo)
            painter.drawEllipse(QPoint(int(right - 4), int(mid)), 7, 7)
            painter.setBrush(glow)
            painter.drawEllipse(QPoint(int(right - 4), int(mid)), 3, 3)
        painter.end()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._place()

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._place()
        self._restart_timer()
