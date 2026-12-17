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


class BadgerTrack(QWidget):
    """The orchestrator's little scene on the state card (owner 2026-12-17: «как будто медоед ходит и
    смотрит»; then «сейчас он просто стоит некрасиво … когда ходит пусто, просто один ходит»).

    On a thin ground line stand tokens of the sites the latest events were about (a circle with the first
    letter). Every event pops its sign over its site — ✓ green, ✗ red, a pin for a lock — and tints the
    token. While the orchestrator learns, the badger walks from site to site where something happens,
    stops, looks and taps it with its «Z» paw; at work it breathes, looks around and now and then strolls
    to a site that had an event; stopped, it sits sad by the first token and the tokens fade.

    Cheap on CPU: one animation drives everything and runs only while something moves (a walk or a sign
    in the air); with the program's live animations off nothing moves, the signs just tint the tokens.
    """

    TOKENS = 6
    STEP_PX_PER_S = 70.0
    POP_MS = 900
    STROLL_MS = (6000, 11000)

    _SIGN = {"success": ("✓", "good"), "fail": ("✗", "bad"), "lock": ("📌", "warn"), "unlock": ("↺", "warn")}

    def __init__(self, parent=None, *, size: int = 40) -> None:
        super().__init__(parent)
        import random

        from ui.widgets.fun.badger import DrawnBadger

        self._random = random.Random()
        self.setFixedHeight(int(size * 1.5))
        self.setMinimumWidth(size * 4)
        self.badger = DrawnBadger(self, size=size)
        self._state = "waiting"
        self._tokens: list[dict] = []          # {"host", "x" (0..1), "tone"}
        self._pops: list[dict] = []            # {"x", "sign", "tone", "t0"}
        self._queue: list[float] = []          # spots to walk to, in order
        self._x = 0.0                          # badger spot 0..1
        self._target = None
        self._facing = 1
        self._last_ms = 0
        self._tick = QVariantAnimation(self)
        self._tick.setStartValue(0.0)
        self._tick.setEndValue(1.0)
        self._tick.setDuration(1000)
        self._tick.setLoopCount(-1)
        self._tick.valueChanged.connect(self._frame)
        self._stroll = QTimer(self)
        self._stroll.setSingleShot(True)
        self._stroll.timeout.connect(self._take_a_stroll)

    # ------------------------------------------------------------------ state from the page
    def set_state(self, state: str) -> None:
        from ui.widgets.fun.mascot import MOOD_ALARM, MOOD_BUSY, MOOD_HAPPY, MOOD_IDLE, MOOD_SAD

        state = str(state)
        self._state = state
        mood = {"learning": MOOD_BUSY, "relearning": MOOD_BUSY, "working": MOOD_HAPPY, "waiting": MOOD_IDLE,
                "stopped": MOOD_SAD, "failed": MOOD_ALARM}.get(state, MOOD_IDLE)
        self.badger.set_mood(mood)
        if state in ("stopped", "failed"):
            self._queue.clear()
            self._target = None
            self._stroll.stop()
            self._go_to(0.0, instant=True)
        elif state == "working":
            self._schedule_stroll()
        self.update()

    def on_events(self, events) -> None:
        """New engine events (dicts with ev and host): tokens, signs, and where the badger walks next."""
        for event in events:
            kind = str(event.get("ev") or "")
            sign = self._SIGN.get(kind)
            host = str(event.get("host") or "")
            if sign is None or not host:
                continue
            token = self._token(host)
            token["tone"] = sign[1]
            self._pops.append({"x": token["x"], "sign": sign[0], "tone": sign[1], "t0": None})
            if self._state in ("learning", "relearning") and (not self._queue or self._queue[-1] != token["x"]):
                self._queue.append(token["x"])
        del self._pops[:-8]
        del self._queue[:-3]
        if self._state in ("learning", "relearning") and self._target is None:
            self._next_target()
        self._wake()
        self.update()

    def tokens(self) -> list[dict]:
        return list(self._tokens)

    # ------------------------------------------------------------------ inner workings
    def _token(self, host: str) -> dict:
        for token in self._tokens:
            if token["host"] == host:
                return token
        if len(self._tokens) >= self.TOKENS:
            self._tokens.pop(0)
        token = {"host": host, "x": 0.0, "tone": "muted"}
        self._tokens.append(token)
        # evenly spread, the newest on the right
        n = len(self._tokens)
        for i, item in enumerate(self._tokens):
            item["x"] = 0.18 + 0.78 * (i + 1) / (self.TOKENS + 0.0) if n else 0.5
        return token

    def _animating(self) -> bool:
        return are_live_animations_enabled() and self.isVisible()

    def _wake(self) -> None:
        if not self._animating():
            self._pops.clear()
            if self._target is not None:
                self._go_to(self._target, instant=True)
                self._target = None
                self._queue.clear()
            return
        if self._tick.state() != QVariantAnimation.State.Running:
            self._last_ms = 0
            self._tick.start()

    def _schedule_stroll(self) -> None:
        if self._state == "working" and self._animating():
            self._stroll.start(self._random.randint(*self.STROLL_MS))

    def _take_a_stroll(self) -> None:
        if self._state != "working":
            return
        spots = [token["x"] for token in self._tokens] or [0.3, 0.7]
        self._queue = [self._random.choice(spots)]
        self._next_target()
        self._wake()

    def _next_target(self) -> None:
        self._target = self._queue.pop(0) if self._queue else None
        if self._target is not None:
            self._facing = 1 if self._target >= self._x else -1

    def _go_to(self, spot: float, *, instant: bool = False) -> None:
        self._x = max(0.0, min(1.0, spot))
        self._place()

    def _place(self) -> None:
        room = max(0, self.width() - self.badger.width())
        self.badger.move(int(room * self._x), max(0, self.height() - self.badger.height() - 2))

    def _frame(self, _value) -> None:
        import time as _time

        now = int(_time.monotonic() * 1000)
        dt = (now - self._last_ms) / 1000.0 if self._last_ms else 0.0
        self._last_ms = now
        moving = False
        if self._target is not None:
            room = max(1, self.width() - self.badger.width())
            step = self.STEP_PX_PER_S * dt / room
            gap = self._target - self._x
            if abs(gap) <= step:
                self._go_to(self._target)
                self._arrive()
            else:
                self._go_to(self._x + step * (1 if gap > 0 else -1))
                # a little bounce of the walk
                self.badger.set_scene_pose(0.0, 10.0 * abs(math.sin(now / 120.0)), 0.0)
            moving = True
        for pop in self._pops:
            if pop["t0"] is None:
                pop["t0"] = now
        self._pops = [pop for pop in self._pops if now - pop["t0"] < self.POP_MS]
        if self._pops:
            moving = True
            self.update()
        if not moving:
            self._tick.stop()
            self.badger.set_scene_pose(0.0, 0.0, 0.0)
            self._schedule_stroll()

    def _arrive(self) -> None:
        # at the site: a tap with the «Z» paw and a look around, then the next site
        self.badger.set_scene_pose(0.6, 30.0, 1.0)
        QTimer.singleShot(260, lambda: self.badger.set_scene_pose(0.0, 0.0, 0.0))
        self._next_target()

    # ------------------------------------------------------------------ Qt
    def paintEvent(self, event):  # noqa: N802
        from PyQt6.QtGui import QFont, QPainter, QPen
        from qfluentwidgets import isDarkTheme

        dark = isDarkTheme()
        tones = {"good": QColor("#4ade80" if dark else "#15803d"), "bad": QColor("#f87171" if dark else "#dc2626"),
                 "warn": QColor("#fbbf24" if dark else "#b45309"), "muted": QColor(255, 255, 255, 90) if dark else QColor(0, 0, 0, 80)}
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ground_y = self.height() - 3
        line = QColor(255, 255, 255, 28) if dark else QColor(0, 0, 0, 24)
        painter.setPen(QPen(line, 1.2, Qt.PenStyle.DashLine))
        painter.drawLine(4, ground_y, self.width() - 4, ground_y)
        stopped = self._state in ("stopped", "failed")
        room = max(0, self.width() - self.badger.width())
        half = self.badger.width() / 2
        font = QFont(self.font())
        font.setPointSizeF(max(6.5, font.pointSizeF() * 0.75))
        font.setBold(True)
        painter.setFont(font)
        r = 8
        for token in self._tokens:
            cx = room * token["x"] + half
            cy = ground_y - r - 3
            tone = QColor(tones["muted"] if stopped else tones.get(token["tone"], tones["muted"]))
            fill = QColor(tone)
            fill.setAlpha(55 if not stopped else 25)
            painter.setPen(QPen(tone, 1.4))
            painter.setBrush(fill)
            painter.drawEllipse(QPoint(int(cx), int(cy)), r, r)
            painter.setPen(tone)
            painter.drawText(int(cx - r), int(cy - r), 2 * r, 2 * r, int(Qt.AlignmentFlag.AlignCenter), token["host"][:1].upper())
        if self._pops:
            import time as _time

            now = int(_time.monotonic() * 1000)
            big = QFont(self.font())
            big.setBold(True)
            painter.setFont(big)
            for pop in self._pops:
                k = (now - (pop["t0"] or now)) / self.POP_MS
                color = QColor(tones.get(pop["tone"], tones["muted"]))
                color.setAlpha(int(255 * max(0.0, 1.0 - k)))
                painter.setPen(color)
                cx = room * pop["x"] + half
                y = ground_y - 2 * r - 8 - 18 * k
                painter.drawText(int(cx - 12), int(y - 14), 24, 16, int(Qt.AlignmentFlag.AlignCenter), pop["sign"])
        painter.end()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._place()

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        self._tick.stop()
        self._stroll.stop()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._place()
        if self._target is not None or self._pops:
            self._wake()
        self._schedule_stroll()
