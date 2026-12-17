"""Small widgets of the orchestrator pages: a card header with an icon, a number tile that counts up.

Animations follow the program's switch of light animations (Appearance → «Живые анимации»,
ui.animation_policy.are_live_animations_enabled): with it off the number is set at once.
"""

from __future__ import annotations

import math

from PyQt6.QtCore import QEasingCurve, QPoint, Qt, QTimer, QVariantAnimation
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


def section_card(parent, title: str, icon=None, hint: str = "") -> tuple[CardWidget, QVBoxLayout]:
    """A card with «[icon] Title» on top and an optional grey hint under it."""
    card = CardWidget(parent)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(10)
    header = QHBoxLayout()
    header.setSpacing(8)
    if icon is not None:
        header.addWidget(_icon_widget(icon, None, 16, card), 0, Qt.AlignmentFlag.AlignVCenter)
    header.addWidget(StrongBodyLabel(title, card), 0, Qt.AlignmentFlag.AlignVCenter)
    header.addStretch(1)
    layout.addLayout(header)
    if hint:
        label = CaptionLabel(hint, card)
        label.setWordWrap(True)
        layout.addWidget(label)
    return card, layout


class StatTile(CardWidget):
    """«[icon] 16 / сайтов знает»: when the number grows it counts up to the new value."""

    def __init__(self, caption: str, icon, color: str, parent=None) -> None:
        super().__init__(parent)
        self._value = 0
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(2)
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


def bind_find(page, bar: FindBar) -> None:
    """Ctrl+F on the page opens the bar."""
    from PyQt6.QtGui import QKeySequence, QShortcut

    shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), page)
    shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    shortcut.activated.connect(bar.open_bar)


class BadgerTrack(QWidget):
    """The program's honey badger on a strip of the state card (owner 2026-12-17: «как будто медоед
    ходит и смотрит»): while the orchestrator learns or relearns it walks back and forth and looks around;
    when it works it sits happy; stopped — sad; failed — alarmed.

    Cheap on CPU: only the small badger widget moves (one animation, ~30 frames a second, only in the
    walking states); with the program's live animations off it just stands.
    """

    WALK_MS = 7000

    def __init__(self, parent=None, *, size: int = 44) -> None:
        super().__init__(parent)
        from ui.widgets.fun.badger import DrawnBadger

        self.setFixedHeight(int(size * 1.35))
        self.setMinimumWidth(size * 2)
        self.badger = DrawnBadger(self, size=size)
        self._walking = False
        self._walk = QVariantAnimation(self)
        self._walk.setStartValue(0.0)
        self._walk.setEndValue(1.0)
        self._walk.setDuration(self.WALK_MS)
        self._walk.setLoopCount(-1)
        self._walk.valueChanged.connect(self._place)
        self._spot = 0.0

    def set_state(self, state: str) -> None:
        from ui.widgets.fun.mascot import MOOD_ALARM, MOOD_BUSY, MOOD_HAPPY, MOOD_IDLE, MOOD_SAD

        mood = {"learning": MOOD_BUSY, "relearning": MOOD_BUSY, "working": MOOD_HAPPY, "waiting": MOOD_IDLE,
                "stopped": MOOD_SAD, "failed": MOOD_ALARM}.get(str(state), MOOD_IDLE)
        self.badger.set_mood(mood)
        walking = state in ("learning", "relearning") and are_live_animations_enabled()
        if walking and not self._walking:
            self._walk.start()
        elif not walking and self._walking:
            self._walk.stop()
        self._walking = walking
        if not walking:
            # stands at the end that fits the state: at work on the right, stopped on the left
            self._spot = 1.0 if state in ("working",) else (0.5 if state == "waiting" else 0.0)
            self._place_at(self._spot)

    def _place(self, value) -> None:
        t = float(value)
        # there and back: 0 -> 1 -> 0 over one loop, eased at the turns
        x = t * 2 if t < 0.5 else 2 - t * 2
        self._place_at(0.5 - 0.5 * math.cos(math.pi * x))

    def _place_at(self, spot: float) -> None:
        room = max(0, self.width() - self.badger.width())
        self.badger.move(int(room * spot), max(0, self.height() - self.badger.height()))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if not self._walking:
            self._place_at(self._spot)

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        self._walk.pause() if self._walking else None

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self._walking:
            self._walk.resume() if self._walk.state() == QVariantAnimation.State.Paused else self._walk.start()
