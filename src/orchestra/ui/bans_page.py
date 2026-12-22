# orchestra/ui/bans_page.py
"""Страница «Запрещённые стратегии» оркестратора (своя вкладка, владелец 2026-12-22; раньше — карточка в настройках).

Список того, что человек сам запретил выбирать для сайта. Запрещают на странице «Сайты оркестратора» (правая кнопка по
строке), здесь запреты видны все вместе. Каждый запрет — ряд: протокол, сайт, стратегия под ним и кнопка «Разрешить»
в самом ряду (владелец 2026-12-22: текст через пробелы с крупным значком — «колхозно»). Встроенных запретов нет.

Всё читается и пишется через orchestra.control в фоне.
"""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    FluentIcon,
    InfoBar,
    PushButton,
    StrongBodyLabel,
    TransparentPushButton,
    isDarkTheme,
)

from orchestra.control import POOL_TITLES, BanRow
from orchestra.native_events import site_label
from orchestra.ui.background import Background
from ui.accessibility import set_control_accessibility
from ui.fluent_dialog import MessageBox
from ui.pages.base_page import BasePage
from ui.widgets.elided_label import ElidedLabel

EMPTY_TITLE = "Запретов нет"
EMPTY_HINT = "Если стратегия мешает сайту, откройте «Сайты оркестратора», нажмите на сайт правой кнопкой и выберите «Запретить»."
ROW_MARGINS = (16, 10, 12, 10)
PILL_WIDTH = 84

# (светлая тема, тёмная тема); остальные протоколы — серые
_POOL_COLORS = {
    "tls": ("#0f6cbd", "#5fb2f2"),
    "quic": ("#7a4fc9", "#b79af0"),
    "http": ("#2b7a3d", "#7cc98d"),
}
_OTHER_COLORS = ("#5c5c5c", "#b4b4b4")


def count_text(n: int) -> str:
    """«1 запрет», «3 запрета», «12 запретов»."""
    if n % 10 == 1 and n % 100 != 11:
        word = "запрет"
    elif n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        word = "запрета"
    else:
        word = "запретов"
    return f"{n} {word}"


class PoolPill(QWidget):
    """Протокол цветной плашкой одной ширины: названия сайтов под ней стоят ровным столбцом."""

    def __init__(self, pool: str, parent=None) -> None:
        super().__init__(parent)
        self._text = {"unknown": "UDP", "tcp_other": "TCP"}.get(pool) or POOL_TITLES.get(pool, pool.upper())
        self._colors = _POOL_COLORS.get(pool, _OTHER_COLORS)
        self.setFixedSize(PILL_WIDTH, 24)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(self._colors[1 if isDarkTheme() else 0])
        back = QColor(color)
        back.setAlpha(38)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(back)
        painter.drawRoundedRect(QRectF(self.rect()), 12, 12)
        font = self.font()
        font.setPixelSize(12)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)


class BanRowWidget(QWidget):
    def __init__(self, row: BanRow, on_allow, parent=None, *, line_above: bool = False) -> None:
        super().__init__(parent)
        self.row = row
        self._line_above = line_above
        line = QHBoxLayout(self)
        line.setContentsMargins(*ROW_MARGINS)
        line.setSpacing(14)
        line.addWidget(PoolPill(row.pool, self), 0, Qt.AlignmentFlag.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.site = ElidedLabel(site_label(row.host), self, strong=True)
        self.strategy = ElidedLabel(row.title or row.strategy, self)
        self.strategy.setTextColor(QColor(96, 96, 96), QColor(180, 180, 180))
        # длинное имя не раздвигает страницу: многоточие, целиком — в подсказке
        texts.addWidget(self.site)
        texts.addWidget(self.strategy)
        line.addLayout(texts, 1)
        self.allow_btn = PushButton("Разрешить", self)
        self.allow_btn.clicked.connect(lambda: on_allow(row))
        set_control_accessibility(self.allow_btn, name=f"Разрешить стратегию {row.title or row.strategy} для {site_label(row.host)}")
        line.addWidget(self.allow_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt
        if not self._line_above:
            return
        # тонкая линия под текстом, а не через всю карточку: ряды отделены, но не расчерчены
        painter = QPainter(self)
        shade = 255 if isDarkTheme() else 0
        left = ROW_MARGINS[0] + PILL_WIDTH + 14
        painter.fillRect(left, 0, self.width() - left - ROW_MARGINS[2], 1, QColor(shade, shade, shade, 18))


class OrchestraBansPage(BasePage):
    def __init__(self, parent=None, *, orchestra_feature):
        super().__init__(
            "Запрещённые стратегии",
            "Какие стратегии вы запретили оркестратору выбирать и для каких сайтов.",
            parent,
            title_key="page.orchestra_bans.title",
            subtitle_key="page.orchestra_bans.subtitle",
        )
        self._orchestra = orchestra_feature
        self._load_bg = Background()
        self._action_bg = Background()
        self._bans: list[BanRow] | None = None
        self.rows: list[BanRowWidget] = []
        self._build_ui()

    def _service(self):
        return self._orchestra.service()

    # ---------------------------------------------------------------- build
    def _build_ui(self) -> None:
        self.top = QWidget(self)
        top = QHBoxLayout(self.top)
        top.setContentsMargins(4, 0, 0, 0)
        self.count_label = BodyLabel("", self.top)
        top.addWidget(self.count_label)
        top.addStretch(1)
        self.clear_bans_btn = TransparentPushButton(FluentIcon.BROOM, "Снять все", self.top)
        self.clear_bans_btn.clicked.connect(self._clear_bans)
        top.addWidget(self.clear_bans_btn)
        self.layout.addWidget(self.top)

        self.list_card = CardWidget(self)
        self._rows_box = QVBoxLayout(self.list_card)
        self._rows_box.setContentsMargins(0, 4, 0, 4)
        self._rows_box.setSpacing(0)
        self.layout.addWidget(self.list_card)

        self.empty_card = CardWidget(self)
        box = QVBoxLayout(self.empty_card)
        box.setContentsMargins(24, 28, 24, 28)
        box.setSpacing(6)
        title = StrongBodyLabel(EMPTY_TITLE, self.empty_card)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(title)
        self.empty_hint = CaptionLabel(EMPTY_HINT, self.empty_card)
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setTextColor(QColor(96, 96, 96), QColor(180, 180, 180))
        box.addWidget(self.empty_hint)
        self.layout.addWidget(self.empty_card)
        self.layout.addStretch(1)
        self._apply([])

    # ---------------------------------------------------------------- data
    def showEvent(self, event) -> None:  # noqa: N802 - Qt
        super().showEvent(event)
        self._reload()

    def cleanup(self) -> None:
        self._load_bg.close()
        self._action_bg.close()
        super().cleanup()

    def _reload(self) -> None:
        self._load_bg.run(self._service().bans, self._apply, self._failed)

    def _apply(self, bans) -> None:
        bans = list(bans)
        if bans != self._bans:
            self._bans = bans
            self._fill(bans)
        for row in self.rows:
            row.allow_btn.setEnabled(True)
        self.clear_bans_btn.setEnabled(True)

    def _fill(self, bans: list[BanRow]) -> None:
        while self._rows_box.count():
            widget = self._rows_box.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self.rows = []
        for index, ban in enumerate(bans):
            row = BanRowWidget(ban, self._unban, self.list_card, line_above=index > 0)
            self._rows_box.addWidget(row)
            self.rows.append(row)
        self.count_label.setText(count_text(len(bans)))
        self.top.setVisible(bool(bans))
        self.list_card.setVisible(bool(bans))
        self.empty_card.setVisible(not bans)

    def _busy(self) -> None:
        """Пока запрет снимается, второй щелчок не нужен; кнопки вернёт _apply."""
        for row in self.rows:
            row.allow_btn.setEnabled(False)
        self.clear_bans_btn.setEnabled(False)

    def _failed(self, error: str) -> None:
        InfoBar.error("Не получилось", error, parent=self.window(), duration=5000)
        self._apply(self._bans or [])

    def _done(self, text: str):
        def done(restarted) -> None:
            suffix = " Оркестратор перезапущен." if restarted is True else ""
            InfoBar.success("Готово", text + suffix, parent=self.window(), duration=2500)
            self._reload()
        return done

    # ---------------------------------------------------------------- actions
    def _unban(self, ban: BanRow) -> None:
        service = self._service()
        self._busy()
        self._action_bg.run(
            lambda: service.unban(ban.host, ban.pool, ban.strategy),
            self._done(f"«{ban.title or ban.strategy}» снова разрешена для {site_label(ban.host)}."),
            self._failed,
        )

    def _clear_bans(self) -> None:
        if not self._confirm_clear(len(self.rows)):
            return
        self._busy()
        self._action_bg.run(self._service().clear_bans, self._done("Все запреты сняты."), self._failed)

    def _confirm_clear(self, count: int) -> bool:
        box = MessageBox("Снять все запреты?", f"У вас {count_text(count)}. Оркестратор снова сможет выбирать эти стратегии.", self.window())
        box.yesButton.setText("Снять")
        box.cancelButton.setText("Отмена")
        return bool(box.exec())
