# orchestra/ui/bans_page.py
"""Страница «Запрещённые стратегии» оркестратора (своя вкладка, владелец 2026-12-22; раньше — карточка в настройках).

Список того, что человек сам запретил выбирать для сайта. Запрещают на странице «Сайты оркестратора» (правая кнопка по
строке), здесь запреты видны все вместе и собраны по сайтам: слева логотип сайта, рядом его имя, под ним по ряду на
запрет — значок способа, название стратегии, протокол и «Разрешить». Цвет есть только у логотипа: по нему сайт и ищут
глазами, остальное спокойное (владелец 2026-12-22: сплошной текст с пробелами — «колхозно», «добавь нормальные иконки»).
Встроенных запретов нет.

Всё читается и пишется через orchestra.control в фоне.
"""

from __future__ import annotations

from itertools import groupby

from PyQt6.QtCore import QRectF, QSize, Qt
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

from app.page_names import PageName
from blockcheck.ui.brand_icons import BrandIcon, named_brand, readable_color
from orchestra.control import POOL_TITLES, BanRow
from orchestra.native_events import site_label, site_name
from orchestra.ui.background import Background
from profile.strategy_families import strategy_family
from profile.ui.strategy_list.icons import strategy_icon
from ui.accessibility import set_control_accessibility
from ui.fluent_dialog import MessageBox
from ui.fluent_widgets import set_tooltip
from ui.pages.base_page import BasePage
from ui.widgets.elided_label import ElidedLabel
from ui.window_adapter import show_page

EMPTY_TITLE = "Запретов нет"
EMPTY_HINT = "Если стратегия мешает сайту, нажмите на него правой кнопкой в «Сайтах оркестратора» и выберите «Запретить»."
SITE_MARGINS = (16, 12, 12, 12)
LOGO_SIZE = 40
MUTED = (QColor(96, 96, 96), QColor(180, 180, 180))  # светлая тема, тёмная тема


def count_text(n: int) -> str:
    """«1 запрет», «3 запрета», «12 запретов»."""
    if n % 10 == 1 and n % 100 != 11:
        word = "запрет"
    elif n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        word = "запрета"
    else:
        word = "запретов"
    return f"{n} {word}"


def site_icon(host: str) -> tuple[str, str]:
    """(значок, фирменный цвет). Без своего логотипа — глобус, у голого адреса или сети — сервер; их цвет обычный."""
    name = site_name(host)
    brand = named_brand(name)
    if brand is not None:
        return brand.icon, brand.color
    return ("fa5s.server" if name.replace(".", "").replace("/", "").isdigit() or ":" in name else "fa5s.globe"), ""


class LogoPlate(QWidget):
    """Логотип на мягкой подложке его же цвета."""

    def __init__(self, icon: str, color: str = "", parent=None, *, size: int = LOGO_SIZE) -> None:
        super().__init__(parent)
        self._color = color
        self.setFixedSize(size, size)
        inner = round(size * 0.55)
        self.icon = BrandIcon(icon, color, self, size=inner)
        self.icon.move((size - inner) // 2, (size - inner) // 2)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = isDarkTheme()
        fill = QColor(readable_color(self._color, light_theme=not dark)) if self._color else MUTED[1 if dark else 0]
        fill = QColor(fill)
        fill.setAlpha(40 if dark else 26)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(self.rect()), 10, 10)


class FamilyGlyph(QWidget):
    """Способ обхода рисунком, тем же, что в списке стратегий профиля; что он значит — в подсказке."""

    def __init__(self, family: str, parent=None) -> None:
        super().__init__(parent)
        self._family = family
        self.setFixedSize(22, 22)
        info = strategy_family(family)
        set_tooltip(self, f"{info.title}: {info.description}")

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt
        color = MUTED[1 if isDarkTheme() else 0].name()
        QPainter(self).drawPixmap(0, 0, strategy_icon(self._family, color, "", 22, self.devicePixelRatioF(), color))


class BanLine(QWidget):
    """Один запрет: способ, название стратегии, протокол, «Разрешить»."""

    def __init__(self, row: BanRow, on_allow, parent=None) -> None:
        super().__init__(parent)
        self.row = row
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(10)
        line.addWidget(FamilyGlyph(row.family, self), 0, Qt.AlignmentFlag.AlignVCenter)
        # длинное название не раздвигает страницу: многоточие, целиком — в подсказке
        self.strategy = ElidedLabel(row.title or row.strategy, self)
        self.strategy.setTextColor(*MUTED)
        line.addWidget(self.strategy, 1, Qt.AlignmentFlag.AlignVCenter)
        self.pool = CaptionLabel({"unknown": "UDP", "tcp_other": "TCP"}.get(row.pool) or POOL_TITLES.get(row.pool, row.pool.upper()), self)
        self.pool.setTextColor(*MUTED)
        self.pool.setMinimumWidth(72)
        line.addWidget(self.pool, 0, Qt.AlignmentFlag.AlignVCenter)
        self.allow_btn = PushButton(FluentIcon.ACCEPT, "Разрешить", self)
        self.allow_btn.setIconSize(QSize(14, 14))
        self.allow_btn.clicked.connect(lambda: on_allow(row))
        set_control_accessibility(self.allow_btn, name=f"Разрешить стратегию {row.title or row.strategy} для {site_label(row.host)}")
        line.addWidget(self.allow_btn, 0, Qt.AlignmentFlag.AlignVCenter)


class SiteBans(QWidget):
    """Сайт с логотипом и всеми его запретами."""

    def __init__(self, host: str, bans: list[BanRow], on_allow, parent=None, *, line_above: bool = False) -> None:
        super().__init__(parent)
        self._line_above = line_above
        line = QHBoxLayout(self)
        line.setContentsMargins(*SITE_MARGINS)
        line.setSpacing(14)
        self.logo = LogoPlate(*site_icon(host), self)
        line.addWidget(self.logo, 0, Qt.AlignmentFlag.AlignTop)
        box = QVBoxLayout()
        box.setSpacing(4)
        self.site = ElidedLabel(site_label(host), self, strong=True)
        box.addWidget(self.site)
        self.lines = [BanLine(ban, on_allow, self) for ban in bans]
        for ban_line in self.lines:
            box.addWidget(ban_line)
        line.addLayout(box, 1)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt
        if not self._line_above:
            return
        # тонкая линия под текстом, а не через всю карточку: сайты отделены, но не расчерчены
        shade = 255 if isDarkTheme() else 0
        left = SITE_MARGINS[0] + LOGO_SIZE + 14
        QPainter(self).fillRect(left, 0, self.width() - left - SITE_MARGINS[2], 1, QColor(shade, shade, shade, 18))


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
        self.sites: list[SiteBans] = []
        self._busy = False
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
        box.setContentsMargins(24, 32, 24, 32)
        box.setSpacing(6)
        box.addWidget(LogoPlate("fa5s.check", "", self.empty_card, size=48), 0, Qt.AlignmentFlag.AlignHCenter)
        box.addSpacing(6)
        title = StrongBodyLabel(EMPTY_TITLE, self.empty_card)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(title)
        self.empty_hint = CaptionLabel(EMPTY_HINT, self.empty_card)
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setTextColor(*MUTED)
        box.addWidget(self.empty_hint)
        box.addSpacing(8)
        self.open_sites_btn = PushButton(FluentIcon.GLOBE, "Открыть «Сайты оркестратора»", self.empty_card)
        self.open_sites_btn.clicked.connect(lambda: show_page(self.window(), PageName.ORCHESTRA_SITES))
        box.addWidget(self.open_sites_btn, 0, Qt.AlignmentFlag.AlignHCenter)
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
        self._busy = False
        bans = list(bans)
        if bans != self._bans:
            self._bans = bans
            self._fill(bans)

    def _fill(self, bans: list[BanRow]) -> None:
        while self._rows_box.count():
            widget = self._rows_box.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self.sites = []
        for host, group in groupby(bans, key=lambda ban: ban.host):  # service.bans() отдаёт их по порядку сайтов
            site = SiteBans(host, list(group), self._unban, self.list_card, line_above=bool(self.sites))
            self._rows_box.addWidget(site)
            self.sites.append(site)
        self.count_label.setText(count_text(len(bans)))
        self.top.setVisible(bool(bans))
        self.list_card.setVisible(bool(bans))
        self.empty_card.setVisible(not bans)

    def _failed(self, error: str) -> None:
        self._busy = False
        InfoBar.error("Не получилось", error, parent=self.window(), duration=5000)

    def _done(self, text: str):
        def done(restarted) -> None:
            suffix = " Оркестратор перезапущен." if restarted is True else ""
            InfoBar.success("Готово", text + suffix, parent=self.window(), duration=2500)
            self._reload()
        return done

    # ---------------------------------------------------------------- actions
    def _unban(self, ban: BanRow) -> None:
        # второй щелчок ждёт ответа; кнопку не выключаем: с выключенной фокус прыгает и страница прокручивается
        if self._busy:
            return
        self._busy = True
        service = self._service()
        self._action_bg.run(
            lambda: service.unban(ban.host, ban.pool, ban.strategy),
            self._done(f"«{ban.title or ban.strategy}» снова разрешена для {site_label(ban.host)}."),
            self._failed,
        )

    def _clear_bans(self) -> None:
        if self._busy or not self._confirm_clear(len(self._bans or [])):
            return
        self._busy = True
        self._action_bg.run(self._service().clear_bans, self._done("Все запреты сняты."), self._failed)

    def _confirm_clear(self, count: int) -> bool:
        box = MessageBox("Снять все запреты?", f"У вас {count_text(count)}. Оркестратор снова сможет выбирать эти стратегии.", self.window())
        box.yesButton.setText("Снять")
        box.cancelButton.setText("Отмена")
        return bool(box.exec())
