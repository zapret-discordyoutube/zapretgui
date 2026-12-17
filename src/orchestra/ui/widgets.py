"""Small widgets of the orchestrator pages: a card header with an icon, a number tile that counts up.

Animations follow the program's switch of light animations (Appearance → «Живые анимации»,
ui.animation_policy.are_live_animations_enabled): with it off the number is set at once.
"""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPoint, Qt, QTimer, QVariantAnimation
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout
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

        if watched is self.edit and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.close_bar()
            return True
        return super().eventFilter(watched, event)


def bind_find(page, bar: FindBar) -> None:
    """Ctrl+F on the page opens the bar."""
    from PyQt6.QtGui import QKeySequence, QShortcut

    shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), page)
    shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    shortcut.activated.connect(bar.open_bar)
