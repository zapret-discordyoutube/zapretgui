"""Сетка плиток DNS-серверов: одна рисуемая поверхность вместо десятков виджетов.

Плитка выглядит как карточка qfluentwidgets (CardWidget): те же фон,
скругление и шрифты. Слева — значок сервера в круге его цвета, рядом
название и пояснение, внизу — основной адрес, метки DNSSEC/IPv6/DoH и результат
замера скорости с цветной точкой. Выбранная плитка мягко подкрашена
акцентом и отмечена галочкой, без рамок. Последняя плитка — «Свой DNS».

Рекламная плитка (kind="promo") — такая же карточка, но широкая: занимает
всё, что осталось в её строке. Это ссылка, а не сервер: щелчок ничего не
применяет, а сообщает странице сигналом promo_clicked. Справа на ней стоят
значки сервисов (DnsTile.icons), у названия — короткая метка (DnsTile.badge).

Перед пояснением может стоять цветная пометка состояния сервера в России:
красная «блокируется» или жёлтая «под угрозой» (DnsTile.status). У заголовка
группы справа от счётчика — короткое пояснение ко всей группе (DnsTile.note).

Щелчок или Enter/пробел выбирает сервер, правая кнопка мыши (или клавиша
меню) на своём DNS открывает меню правки. К плитке под клавиатурным курсором
страница прокручивается, только когда курсор двигает сам пользователь
(стрелки, Tab): фокус, пришедший без клавиатуры, страницу не двигает.

Движение (только при включённых «лёгких анимациях»):
- «зарядка»: по щелчку от верхней точки значка по кругу бежит комета
  (яркая голова со свечением и тающий хвост) и всегда проходит полный круг
  за CHARGE_MS — даже если Windows записала DNS за доли секунды. Если
  запись дольше, комета кружит дальше, пока DNS не встанет;
- круг замкнулся и DNS встал — значок делает полный оборот, от него
  расходится свечение цвета сервера, галочка «выпрыгивает»;
- у выбранного сервера значок мягко светится всегда.
Анимации — QVariantAnimation (общий выключатель анимаций подменяет только
QPropertyAnimation) и перерисовывают лишь свои плитки.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from PyQt6.QtCore import QEasingCurve, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt6.QtWidgets import QSizePolicy, QWidget

from ui.ui_activity import LiveTimer
from qfluentwidgets import FluentIcon, getFont, isDarkTheme, themeColor

from dns.dns_providers import STATUS_AT_RISK, STATUS_BLOCKED, STATUS_SILENT
from profile.ui.profile_icon import profile_icon_pixmap
from ui.accessibility import set_control_accessibility
from ui.animation_policy import are_live_animations_enabled
from ui.fluent_widgets import set_area_tooltip
from ui.theme import get_cached_qta_pixmap, get_theme_tokens, to_qcolor


ADD_TILE_KEY = "__add__"
PROMO_TILE_KEY = "__promo__"

# Комета проходит полный круг за это время, как бы быстро ни встал DNS.
CHARGE_MS = 650
# После полного круга, пока DNS ещё пишется, комета делает оборот за это время.
ORBIT_PERIOD_MS = 800
FRAME_MS = 16
SETTLE_MS = 950


def ease_out_cubic(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 1.0 - (1.0 - t) ** 3


def pop_scale(t: float) -> float:
    """Галочка «выпрыгивает»: 0 → чуть больше 1 → 1 за первые 55 % времени."""
    t = min(max(t / 0.55, 0.0), 1.0)
    back = 2.2
    t -= 1.0
    return 1.0 + (back + 1.0) * t ** 3 + back * t ** 2


def paint_glow(painter: QPainter, center: QPointF, radius: float, color: QColor, strength: float) -> None:
    """Мягкое круглое свечение: цвет в центре, прозрачность к краю."""
    if radius <= 0 or strength <= 0:
        return
    gradient = QRadialGradient(center, radius)
    inner = QColor(color)
    inner.setAlphaF(min(1.0, 0.55 * strength))
    middle = QColor(color)
    middle.setAlphaF(min(1.0, 0.22 * strength))
    outer = QColor(color)
    outer.setAlphaF(0.0)
    gradient.setColorAt(0.0, inner)
    gradient.setColorAt(0.55, middle)
    gradient.setColorAt(1.0, outer)
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawEllipse(center, radius, radius)
    painter.restore()


def ease_in_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 0.5 - 0.5 * math.cos(math.pi * t)


def comet_geometry(elapsed_ms: float) -> tuple[float, float, bool]:
    """(угол головы от 12 часов по часовой, длина хвоста в градусах, круг пройден).

    Первые CHARGE_MS голова разгоняется от 12 часов и проходит полный круг,
    хвост тянется за ней от старта. Дальше комета кружит с хвостом 140°.
    """
    if elapsed_ms < CHARGE_MS:
        head = 360.0 * ease_in_out(elapsed_ms / CHARGE_MS)
        return head, max(head, 1.0), False
    turns = (elapsed_ms - CHARGE_MS) / ORBIT_PERIOD_MS
    return (360.0 * turns) % 360.0, 140.0, True


def paint_comet(
    painter: QPainter,
    center: QPointF,
    radius: float,
    head_deg: float,
    tail_deg: float,
    color: QColor,
    *,
    width: float = 2.4,
    head_radius: float = 2.8,
) -> None:
    """Комета по кругу: тающий хвост из коротких отрезков и яркая голова со свечением.

    Углы — от 12 часов по часовой стрелке.
    """
    steps = max(6, int(tail_deg / 6))
    painter.save()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    box = QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2)
    for step in range(steps):
        share = (step + 1) / steps  # 0 — кончик хвоста, 1 — у головы
        segment_end = head_deg - tail_deg * (1.0 - share)
        segment = tail_deg / steps + 0.8
        faded = QColor(color)
        faded.setAlphaF(min(1.0, 0.08 + 0.92 * share ** 1.6))
        pen = QPen(faded, width * (0.55 + 0.45 * share))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        # В Qt 0° — 3 часа, против часовой; переводим «от 12 по часовой».
        painter.drawArc(box, int((90.0 - segment_end) * 16), int(segment * 16))
    radians = math.radians(90.0 - head_deg)
    head = QPointF(center.x() + radius * math.cos(radians), center.y() - radius * math.sin(radians))
    paint_glow(painter, head, head_radius * 3.2, color, 1.4)
    painter.setPen(Qt.PenStyle.NoPen)
    tip = QColor(color).lighter(135)
    painter.setBrush(tip)
    painter.drawEllipse(head, head_radius, head_radius)
    painter.restore()


# Пороги цветной точки замера, мс.
LATENCY_FAST_MS = 50
LATENCY_OK_MS = 120


@dataclass(frozen=True, slots=True)
class GridTexts:
    """Надписи сетки; страница передаёт их на языке интерфейса."""

    measuring: str = "замер…"
    timeout: str = "нет ответа"
    ms: str = "{ms} мс"
    applying: str = "применяю…"
    selected: str = "выбран"
    not_selected: str = "не выбран"
    fastest: str = "быстрее всех"
    custom_hint: str = "свой DNS, меню правки — клавиша меню"
    add: str = "Свой DNS"
    status_blocked: str = "блокируется"
    status_at_risk: str = "под угрозой"
    status_silent: str = "не отвечает"
    grid_name: str = "DNS-серверы"
    grid_description: str = "Стрелки — выбор плитки, Enter или пробел — применить DNS."


@dataclass(frozen=True, slots=True)
class DnsTile:
    """Плитка сервера, плитка «Свой DNS», рекламная плитка или заголовок группы.

    kind: "provider" | "add" | "promo" | "group".
    status: "" — обычный сервер, "blocked" — в России блокируется,
    "at_risk" — может попасть под блокировку. У группы note — пояснение
    справа от её названия.
    latency: "" — не замеряли, "measuring" — идёт замер, "ok" — есть
    время в latency_ms, "timeout" — сервер не ответил.
    У рекламной плитки badge — метка рядом с названием, icons — значки
    сервисов справа: пары (имя значка, цвет); address — имя сайта-ссылки.
    """

    kind: str
    key: str = ""
    title: str = ""
    note: str = ""
    address: str = ""
    icon_name: str = ""
    color: str = ""
    selected: bool = False
    pending: bool = False
    has_ipv6: bool = False
    has_doh: bool = False
    has_dnssec: bool = False
    custom: bool = False
    latency: str = ""
    latency_ms: float = 0.0
    fastest: bool = False
    counter: str = ""
    tooltip: str = ""
    status: str = ""
    badge: str = ""
    icons: tuple[tuple[str, str], ...] = ()
    choice: str = ""  # рекламная плитка: какой сервер ставит щелчок по ней (сайт открывает только сама ссылка)

    @property
    def clickable(self) -> bool:
        return self.kind in ("provider", "add", "promo")


def badge_color(color: str, tokens, dark: bool) -> QColor:
    """Цвет значка сервера; тёмные фирменные цвета в тёмной теме осветляются."""
    result = QColor(color) if color else to_qcolor(tokens.fg_muted)
    if dark and result.lightnessF() < 0.55:
        result = result.lighter(150)
    return result


def status_text(tile: DnsTile, texts: GridTexts = GridTexts()) -> str:
    """Подпись пометки состояния или пустая строка."""
    if tile.status == STATUS_BLOCKED:
        return texts.status_blocked
    if tile.status == STATUS_AT_RISK:
        return texts.status_at_risk
    if tile.status == STATUS_SILENT:
        return texts.status_silent
    return ""


def status_color(status: str, dark: bool) -> QColor | None:
    """Цвет пометки: красный — блокируется, жёлтый — под угрозой, серый — не отвечает."""
    if status == STATUS_BLOCKED:
        return QColor("#f85149" if dark else "#cf222e")
    if status == STATUS_AT_RISK:
        return QColor("#d29922" if dark else "#9a6700")
    if status == STATUS_SILENT:
        return QColor("#8b949e" if dark else "#57606a")
    return None


def latency_text(tile: DnsTile, texts: GridTexts = GridTexts()) -> str:
    if tile.latency == "measuring":
        return texts.measuring
    if tile.latency == "timeout":
        return texts.timeout
    if tile.latency == "ok":
        return texts.ms.format(ms=max(1, round(tile.latency_ms)))
    return ""


def tile_accessible_text(tile: DnsTile, texts: GridTexts = GridTexts()) -> str:
    if tile.kind == "add":
        return ", ".join(part for part in (tile.title or texts.add, tile.note) if part)
    if tile.kind == "promo":
        return ", ".join(part for part in (tile.title, tile.badge, tile.note, tile.address) if part)
    parts = [tile.title, texts.selected if tile.selected else texts.not_selected]
    if tile.pending:
        parts.append(texts.applying)
    state = status_text(tile, texts)
    if state:
        parts.append(state)
    if tile.note:
        parts.append(tile.note)
    if tile.address:
        parts.append(tile.address)
    if tile.has_dnssec:
        parts.append("DNSSEC")
    speed = latency_text(tile, texts)
    if speed:
        parts.append(speed + (f", {texts.fastest}" if tile.fastest else ""))
    if tile.custom:
        parts.append(texts.custom_hint)
    return ", ".join(parts)


class DnsProviderGrid(QWidget):
    """Сетка плиток. Данные задаёт страница через set_tiles()."""

    activated = pyqtSignal(str)
    add_clicked = pyqtSignal()
    promo_clicked = pyqtSignal()
    context_menu_wanted = pyqtSignal(str, QPoint)

    TILE_MIN_WIDTH = 250
    TILE_HEIGHT = 92
    GAP = 8
    GROUP_HEIGHT = 38
    SCROLLBAR_GUTTER = 14
    FLASH_MS = 560
    _RADIUS = 6.0
    _BADGE = 38
    _ICON = 18
    _PAD = 14
    # Рекламная плитка: значки сервисов справа, если после текста осталось место.
    _PROMO_ICON_BOX = 30
    _PROMO_ICON = 15
    _PROMO_ICON_GAP = 8

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tiles: list[DnsTile] = []
        self._rects: list[QRect] = []
        self._columns = 1
        self._hover = -1
        self._cursor = -1
        self._pressed = -1
        self._promo_link = QRect()  # где на рекламной плитке стоит ссылка: её считает отрисовка
        self._flash: dict[str, float] = {}
        self._texts = GridTexts()
        self._flash_anim = QVariantAnimation(self)
        self._flash_anim.setStartValue(1.0)
        self._flash_anim.setEndValue(0.0)
        self._flash_anim.setDuration(self.FLASH_MS)
        self._flash_anim.valueChanged.connect(self._on_flash_value)
        self._flash_anim.finished.connect(self._on_flash_finished)
        # «Зарядка» кометой: ключ → момент начала; кадры идут от QTimer.
        self._clock = time.monotonic
        self._charging: dict[str, float] = {}
        # DNS уже встал, но комета ещё не замкнула круг: оборот — после.
        self._landed: set[str] = set()
        self._ticker = LiveTimer(self, catch_up=False)
        self._ticker.setInterval(FRAME_MS)
        self._ticker.timeout.connect(self._tick)
        # «DNS встал»: оборот значка, свечение, галочка.
        self._settle: dict[str, float] = {}
        self._settle_anim = QVariantAnimation(self)
        self._settle_anim.setStartValue(0.0)
        self._settle_anim.setEndValue(1.0)
        self._settle_anim.setDuration(SETTLE_MS)
        self._settle_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._settle_anim.valueChanged.connect(self._on_settle_value)
        self._settle_anim.finished.connect(self._on_settle_finished)
        self.setObjectName("dnsProviderGrid")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        set_control_accessibility(self, name=self._texts.grid_name, description=self._texts.grid_description)

    # ── данные ───────────────────────────────────────────────

    def set_texts(self, texts: GridTexts) -> None:
        self._texts = texts
        self._sync_accessibility()
        self.update()

    def tiles(self) -> list[DnsTile]:
        return list(self._tiles)

    def tile(self, key: str) -> DnsTile | None:
        index = self._index_of(key)
        return self._tiles[index] if index >= 0 else None

    def set_tiles(self, tiles: list[DnsTile]) -> None:
        cursor_key = self._key_at(self._cursor)
        self._tiles = list(tiles)
        self._hover = -1
        self._pressed = -1
        self._relayout()
        self._cursor = self._index_of(cursor_key)
        self._sync_accessibility()
        self._sync_charging()
        self.update()

    def is_charging(self, key: str | None = None) -> bool:
        """Идёт ли «зарядка» кометой (у плитки key или у любой)."""
        return key in self._charging if key else bool(self._charging)

    def settling_keys(self) -> list[str]:
        return list(self._settle)

    def settle(self, key: str) -> None:
        """DNS встал: значок делает оборот, расходится свечение, выпрыгивает галочка."""
        if not key or not are_live_animations_enabled():
            return
        self._settle[key] = 0.0
        self._settle_anim.stop()
        self._settle_anim.start()

    def _sync_charging(self) -> None:
        if not are_live_animations_enabled():
            self._charging.clear()
            self._landed.clear()
            self._ticker.stop()
            return
        now = self._clock()
        by_key = {tile.key: tile for tile in self._tiles if tile.kind == "provider"}
        for key, tile in by_key.items():
            if tile.pending and key not in self._charging:
                self._charging[key] = now
                self._landed.discard(key)
        for key in list(self._charging):
            tile = by_key.get(key)
            if tile is not None and tile.pending:
                continue
            if tile is not None and tile.selected:
                self._landed.add(key)  # DNS встал — оборот, когда круг замкнётся
            else:
                self._charging.pop(key, None)  # не получилось или плитки больше нет
                self._landed.discard(key)
        self._finish_charged(now)
        if self._charging and not self._ticker.isActive():
            self._ticker.start()
        elif not self._charging:
            self._ticker.stop()

    def _finish_charged(self, now: float) -> None:
        for key in list(self._landed):
            if (now - self._charging.get(key, now)) * 1000.0 >= CHARGE_MS:
                self._charging.pop(key, None)
                self._landed.discard(key)
                self.settle(key)
                index = self._index_of(key)
                if index >= 0:
                    self.update(self._rects[index])

    def _tick(self) -> None:
        self._finish_charged(self._clock())
        for key in self._charging:
            index = self._index_of(key)
            if index >= 0:
                self.update(self._rects[index])
        if not self._charging:
            self._ticker.stop()

    def _looks_pending(self, tile: DnsTile) -> bool:
        return tile.pending or tile.key in self._charging

    def _on_settle_value(self, value) -> None:
        for key in list(self._settle):
            self._settle[key] = float(value)
            index = self._index_of(key)
            if index >= 0:
                self.update(self._rects[index])

    def _on_settle_finished(self) -> None:
        keys, self._settle = list(self._settle), {}
        for key in keys:
            index = self._index_of(key)
            if index >= 0:
                self.update(self._rects[index])

    def flash(self, key: str) -> None:
        """Плитка коротко вспыхивает акцентом — выбор принят."""
        if not key or not are_live_animations_enabled():
            return
        self._flash[key] = 1.0
        self._flash_anim.stop()
        self._flash_anim.start()

    def tile_rect(self, key: str) -> QRect:
        index = self._index_of(key)
        return QRect(self._rects[index]) if index >= 0 else QRect()

    # ── раскладка ────────────────────────────────────────────

    def _relayout(self) -> None:
        width = max(self.width() - self.SCROLLBAR_GUTTER, self.TILE_MIN_WIDTH)
        columns = max(1, (width + self.GAP) // (self.TILE_MIN_WIDTH + self.GAP))
        tile_width = (width - self.GAP * (columns - 1)) // columns
        self._columns = columns
        self._rects = []
        y = 0
        column = 0
        for tile in self._tiles:
            if tile.kind == "promo":
                # Рекламная плитка забирает остаток строки, а если строка полна — целую новую.
                if column >= columns:
                    column = 0
                    y += self.TILE_HEIGHT + self.GAP
                left = column * (tile_width + self.GAP)
                self._rects.append(QRect(left, y, width - left, self.TILE_HEIGHT))
                column = columns
                continue
            if tile.kind != "group":
                if column >= columns:
                    column = 0
                    y += self.TILE_HEIGHT + self.GAP
                self._rects.append(QRect(column * (tile_width + self.GAP), y, tile_width, self.TILE_HEIGHT))
                column += 1
                continue
            if column:
                y += self.TILE_HEIGHT + self.GAP
                column = 0
            if y:
                y += 10
            self._rects.append(QRect(0, y, width, self.GROUP_HEIGHT))
            y += self.GROUP_HEIGHT
        if column:
            y += self.TILE_HEIGHT
        height = max(y, self.TILE_HEIGHT)
        if self.height() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._relayout()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.TILE_MIN_WIDTH * 3, self.height())

    def _key_at(self, index: int) -> str:
        if 0 <= index < len(self._tiles) and self._tiles[index].clickable:
            return self._tiles[index].key
        return ""

    def _index_of(self, key: str) -> int:
        if not key:
            return -1
        for index, tile in enumerate(self._tiles):
            if tile.clickable and tile.key == key:
                return index
        return -1

    def index_at(self, point: QPoint) -> int:
        for index, rect in enumerate(self._rects):
            if self._tiles[index].clickable and rect.contains(point):
                return index
        return -1

    def _clickable(self) -> list[int]:
        return [index for index, tile in enumerate(self._tiles) if tile.clickable]

    # ── отрисовка ────────────────────────────────────────────

    def paintEvent(self, event) -> None:  # noqa: N802
        tokens = get_theme_tokens()
        dark = isDarkTheme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dirty = event.rect()
        for index, rect in enumerate(self._rects):
            if not rect.intersects(dirty):
                continue
            tile = self._tiles[index]
            if tile.kind == "group":
                self._paint_group(painter, rect, tile, tokens)
            elif tile.kind == "add":
                self._paint_add_tile(painter, index, rect, tile, tokens, dark)
            elif tile.kind == "promo":
                self._paint_promo(painter, index, rect, tile, tokens, dark)
            else:
                self._paint_provider(painter, index, rect, tile, tokens, dark)
        painter.end()

    def _paint_group(self, painter: QPainter, rect: QRect, tile: DnsTile, tokens) -> None:
        title_font = getFont(14, QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(to_qcolor(tokens.fg))
        area = rect.adjusted(2, 0, 0, -8)
        align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
        painter.drawText(area, align, tile.title)
        if tile.counter:
            offset = QFontMetrics(title_font).horizontalAdvance(tile.title) + 10
            painter.setFont(getFont(12))
            painter.setPen(to_qcolor(tokens.fg_faint))
            painter.drawText(area.adjusted(offset, 0, 0, -1), align, tile.counter)
            offset += QFontMetrics(getFont(12)).horizontalAdvance(tile.counter)
        else:
            offset = QFontMetrics(title_font).horizontalAdvance(tile.title)
        if tile.note:
            note_font = getFont(12)
            note_area = area.adjusted(offset + 14, 0, 0, -1)
            if note_area.width() > 40:
                painter.setFont(note_font)
                painter.setPen(to_qcolor(tokens.fg_faint))
                painter.drawText(
                    note_area,
                    align,
                    QFontMetrics(note_font).elidedText(tile.note, Qt.TextElideMode.ElideRight, note_area.width()),
                )

    def _card_path(self, rect: QRect) -> QPainterPath:
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), self._RADIUS, self._RADIUS)
        return path

    def _paint_card(self, painter: QPainter, index: int, rect: QRect, tile: DnsTile, dark: bool) -> None:
        """Фон и рамка — как у CardWidget; выбранная подкрашена акцентом."""
        hovered = index == self._hover or (index == self._cursor and self.hasFocus())
        pressed = index == self._pressed
        if dark:
            fill = QColor(255, 255, 255, 8 if pressed else (21 if hovered else 13))
            border = QColor(255, 255, 255, 18 if pressed else 13) if (hovered or pressed) else QColor(0, 0, 0, 48)
        else:
            fill = QColor(255, 255, 255, 118 if pressed else (230 if hovered else 170))
            border = QColor(0, 0, 0, 27 if hovered else 15)
        tint_alpha = (22 if dark else 26) if tile.selected else 0
        flash = self._flash.get(tile.key, 0.0)
        if flash > 0:
            tint_alpha += int(70 * flash)
        path = self._card_path(rect)
        painter.fillPath(path, fill)
        if tint_alpha:
            tint = QColor(themeColor())
            tint.setAlpha(min(255, tint_alpha))
            painter.fillPath(path, tint)
        painter.setPen(border)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

    def _paint_badge(self, painter: QPainter, center_x: int, center_y: int, tile: DnsTile, tokens, dark: bool) -> None:
        """Значок сервера в мягком круге его цвета, со свечением и движением."""
        color = badge_color(tile.color, tokens, dark)
        center = QPointF(center_x, center_y)
        half = self._BADGE / 2
        settle = self._settle.get(tile.key)

        # Свечение: мягкое у выбранного сервера, вспышка — когда DNS только что встал.
        if tile.selected:
            paint_glow(painter, center, half + 10, color, 0.55 if dark else 0.4)
        if settle is not None:
            burst = ease_out_cubic(settle)
            paint_glow(painter, center, half + 6 + 26 * burst, color, 1.4 * (1.0 - settle))
            ring = QColor(color)
            ring.setAlphaF(max(0.0, 0.8 * (1.0 - burst)))
            painter.save()
            painter.setPen(QPen(ring, 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, half + 16 * burst, half + 16 * burst)
            painter.restore()

        back = QColor(color)
        back.setAlpha(46 if dark else 34)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(back)
        painter.drawEllipse(center, half, half)

        icon = profile_icon_pixmap(tile.icon_name or "fa5s.server", color=color.name(), size=self._ICON)
        painter.save()
        painter.translate(center)
        if settle is not None:
            painter.rotate(360.0 * ease_out_cubic(settle))
            scale = 1.0 + 0.18 * math.sin(math.pi * min(settle / 0.6, 1.0))
            painter.scale(scale, scale)
        painter.drawPixmap(-self._ICON // 2, -self._ICON // 2, icon)
        painter.restore()

        started = self._charging.get(tile.key)
        if started is not None:
            head, tail, _looping = comet_geometry((self._clock() - started) * 1000.0)
            paint_comet(painter, center, half + 3.5, head, tail, QColor(themeColor()))

    def _paint_provider(self, painter: QPainter, index: int, rect: QRect, tile: DnsTile, tokens, dark: bool) -> None:
        painter.save()
        self._paint_card(painter, index, rect, tile, dark)
        pad = self._PAD
        # Свечение не выходит за карточку: перерисовывается только её прямоугольник.
        painter.setClipPath(self._card_path(rect))
        self._paint_badge(painter, rect.left() + pad + self._BADGE // 2, rect.top() + pad + self._BADGE // 2, tile, tokens, dark)
        painter.setClipping(False)

        text_left = rect.left() + pad + self._BADGE + 12
        right = rect.right() - pad
        mark_width = 0
        looks_pending = self._looks_pending(tile)
        if tile.selected or looks_pending:
            mark_width = 26
            self._paint_mark(painter, QRect(right - 18, rect.top() + pad, 18, 18), tile)

        title_font = getFont(14, QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(to_qcolor(tokens.fg))
        title_rect = QRect(text_left, rect.top() + pad - 3, right - text_left - mark_width, 22)
        painter.drawText(
            title_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            QFontMetrics(title_font).elidedText(tile.title, Qt.TextElideMode.ElideRight, title_rect.width()),
        )
        note = self._texts.applying if looks_pending else tile.note
        note_rect = QRect(text_left, rect.top() + pad + 19, right - text_left - mark_width, 18)
        if not looks_pending:
            note_rect.setLeft(note_rect.left() + self._paint_status(painter, note_rect, tile, dark))
        self._paint_text(
            painter,
            note_rect,
            note,
            size=12,
            color=QColor(themeColor()) if looks_pending else to_qcolor(tokens.fg_muted),
        )
        self._paint_footer(painter, QRect(rect.left() + pad, rect.bottom() - pad - 17, rect.width() - 2 * pad, 18), tile, tokens, dark)
        painter.restore()

    def _paint_status(self, painter: QPainter, area: QRect, tile: DnsTile, dark: bool) -> int:
        """Пометка «блокируется» / «под угрозой» в начале строки пояснения.

        Возвращает ширину, занятую пометкой вместе с отступом после неё.
        """
        label = status_text(tile, self._texts)
        color = status_color(tile.status, dark)
        if not label or color is None:
            return 0
        font = getFont(10, QFont.Weight.DemiBold)
        width = QFontMetrics(font).horizontalAdvance(label) + 12
        if width > area.width():
            return 0
        box = QRectF(area.left(), area.center().y() - 7.5, width, 16)
        back = QColor(color)
        back.setAlpha(46 if dark else 30)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(back)
        painter.drawRoundedRect(box, 8, 8)
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), label)
        return width + 6

    def _paint_mark(self, painter: QPainter, area: QRect, tile: DnsTile) -> None:
        """Галочка выбранного сервера; пока DNS применяется — пустое кольцо-гнездо."""
        accent = QColor(themeColor())
        box = QRectF(area).adjusted(1, 1, -1, -1)
        if self._looks_pending(tile):
            faint = QColor(accent)
            faint.setAlphaF(0.35)
            painter.setPen(QPen(faint, 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(box.adjusted(1, 1, -1, -1))
            return
        settle = self._settle.get(tile.key)
        painter.save()
        if settle is not None:
            scale = max(0.0, pop_scale(settle))
            painter.translate(box.center())
            painter.scale(scale, scale)
            painter.translate(-box.center())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(box)
        check = box.adjusted(4, 4, -4, -4)
        FluentIcon.ACCEPT.render(painter, check, fill="#000000" if isDarkTheme() else "#ffffff")
        painter.restore()

    def _paint_footer(self, painter: QPainter, area: QRect, tile: DnsTile, tokens, dark: bool) -> None:
        """Нижняя строка: адрес, метки DNSSEC/IPv6/DoH и скорость справа."""
        right = area.right()
        speed = latency_text(tile, self._texts)
        if speed:
            font = getFont(12, QFont.Weight.DemiBold if tile.fastest else QFont.Weight.Normal)
            metrics = QFontMetrics(font)
            text_width = metrics.horizontalAdvance(speed)
            painter.setFont(font)
            painter.setPen(QColor(themeColor()) if tile.fastest else to_qcolor(tokens.fg_muted))
            painter.drawText(
                QRect(right - text_width, area.top(), text_width, area.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                speed,
            )
            dot_color = self._latency_color(tile, tokens, dark)
            if tile.fastest:
                # У самого быстрого вместо точки — молния акцентного цвета.
                bolt = get_cached_qta_pixmap("fa5s.bolt", color=QColor(themeColor()).name(), size=11)
                painter.drawPixmap(right - text_width - 13, area.center().y() - 6, bolt)
                right -= text_width + 22
            elif dot_color is not None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(dot_color)
                painter.drawEllipse(QRectF(right - text_width - 12, area.center().y() - 3.5, 7, 7))
                right -= text_width + 20
            else:
                right -= text_width + 10

        x = area.left()
        address_font = QFont("Consolas")
        address_font.setPixelSize(12)
        address_font.setStyleHint(QFont.StyleHint.Monospace)
        painter.setFont(address_font)
        painter.setPen(to_qcolor(tokens.fg_muted))
        metrics = QFontMetrics(address_font)
        badges = [
            label
            for label, on in (("DNSSEC", tile.has_dnssec), ("IPv6", tile.has_ipv6), ("DoH", tile.has_doh))
            if on
        ]
        badge_font = getFont(10, QFont.Weight.DemiBold)
        badge_metrics = QFontMetrics(badge_font)

        def total_width() -> int:
            return sum(badge_metrics.horizontalAdvance(label) + 14 for label in badges)

        # Адрес важнее меток: на узкой плитке лишние метки убираются с конца.
        while badges and metrics.horizontalAdvance(tile.address) + 10 + total_width() > right - x:
            badges.pop()
        badges_width = total_width()
        # +2: ширина строки бывает дробной, без запаса полный адрес обрезался бы многоточием.
        address_width = max(0, min(metrics.horizontalAdvance(tile.address) + 2, right - x - badges_width - 8))
        if tile.address and address_width > 12:
            painter.drawText(
                QRect(x, area.top(), address_width, area.height()),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(tile.address, Qt.TextElideMode.ElideRight, address_width),
            )
            x += address_width + 8
        painter.setFont(badge_font)
        for label in badges:
            width = badge_metrics.horizontalAdvance(label) + 10
            if x + width > right:
                break
            box = QRectF(x, area.center().y() - 8, width, 16)
            back = QColor(255, 255, 255, 18) if dark else QColor(0, 0, 0, 12)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(back)
            painter.drawRoundedRect(box, 8, 8)
            painter.setPen(to_qcolor(tokens.fg_muted))
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), label)
            x += width + 4

    @staticmethod
    def _latency_color(tile: DnsTile, tokens, dark: bool) -> QColor | None:
        if tile.latency == "ok":
            if tile.latency_ms <= LATENCY_FAST_MS:
                return QColor("#3fb950" if dark else "#1a7f37")
            if tile.latency_ms <= LATENCY_OK_MS:
                return QColor("#d29922" if dark else "#9a6700")
            return QColor("#f85149" if dark else "#cf222e")
        if tile.latency == "timeout":
            return to_qcolor(tokens.fg_faint)
        return None

    def _paint_add_tile(self, painter: QPainter, index: int, rect: QRect, tile: DnsTile, tokens, dark: bool) -> None:
        """Плитка «Свой DNS»: без подкраски, плюс в круге и подпись по центру."""
        painter.save()
        self._paint_card(painter, index, rect, tile, dark)
        painter.setOpacity(0.9)
        badge_center_x = rect.left() + self._PAD + self._BADGE // 2
        badge_center_y = rect.center().y()
        half = self._BADGE / 2
        ring = QColor(themeColor())
        ring.setAlpha(40 if dark else 30)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ring)
        painter.drawEllipse(QRectF(badge_center_x - half, badge_center_y - half, self._BADGE, self._BADGE))
        plus = QRectF(badge_center_x - 8, badge_center_y - 8, 16, 16)
        FluentIcon.ADD.render(painter, plus, fill=QColor(themeColor()).name())
        text_left = rect.left() + self._PAD + self._BADGE + 12
        text_width = rect.right() - self._PAD - text_left
        self._paint_text(painter, QRect(text_left, badge_center_y - 20, text_width, 22), tile.title, size=14, weight=QFont.Weight.DemiBold, color=to_qcolor(tokens.fg))
        self._paint_text(painter, QRect(text_left, badge_center_y + 1, text_width, 18), tile.note, size=12, color=to_qcolor(tokens.fg_muted))
        painter.restore()

    def _paint_promo(self, painter: QPainter, index: int, rect: QRect, tile: DnsTile, tokens, dark: bool) -> None:
        """Рекламная плитка: значок, название с меткой, пояснение, имя сайта и значки сервисов."""
        painter.save()
        self._paint_card(painter, index, rect, tile, dark)
        pad = self._PAD
        color = badge_color(tile.color, tokens, dark)
        painter.setClipPath(self._card_path(rect))
        self._paint_badge(painter, rect.left() + pad + self._BADGE // 2, rect.top() + pad + self._BADGE // 2, tile, tokens, dark)
        painter.setClipping(False)

        text_left = rect.left() + pad + self._BADGE + 12
        right = self._paint_promo_icons(painter, rect, text_left, tile, tokens, dark)

        title_font = getFont(14, QFont.Weight.DemiBold)
        title_metrics = QFontMetrics(title_font)
        title_width = min(title_metrics.horizontalAdvance(tile.title) + 2, right - text_left)
        painter.setFont(title_font)
        painter.setPen(to_qcolor(tokens.fg))
        title_rect = QRect(text_left, rect.top() + pad - 3, title_width, 22)
        painter.drawText(
            title_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            title_metrics.elidedText(tile.title, Qt.TextElideMode.ElideRight, title_rect.width()),
        )
        if tile.badge:
            label_font = getFont(10, QFont.Weight.DemiBold)
            label_width = QFontMetrics(label_font).horizontalAdvance(tile.badge) + 12
            label_left = title_rect.right() + 9
            if label_left + label_width <= right:
                box = QRectF(label_left, title_rect.center().y() - 7.5, label_width, 16)
                back = QColor(color)
                back.setAlpha(46 if dark else 34)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(back)
                painter.drawRoundedRect(box, 8, 8)
                painter.setFont(label_font)
                painter.setPen(color if dark else color.darker(170))
                painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), tile.badge)
        self._paint_text(
            painter,
            QRect(text_left, rect.top() + pad + 19, right - text_left, 18),
            tile.note,
            size=12,
            color=to_qcolor(tokens.fg_muted),
        )

        # Нижняя строка — имя сайта цветом ссылки и стрелка «откроется в браузере».
        link = QColor(themeColor())
        address_font = QFont("Consolas")
        address_font.setPixelSize(12)
        address_font.setStyleHint(QFont.StyleHint.Monospace)
        metrics = QFontMetrics(address_font)
        footer = QRect(rect.left() + pad, rect.bottom() - pad - 17, right - rect.left() - pad, 18)
        address_width = min(metrics.horizontalAdvance(tile.address) + 2, footer.width() - 18)
        self._promo_link = QRect(footer.left() - 4, footer.top() - 4, address_width + 26, footer.height() + 8)
        if tile.address and address_width > 12:
            painter.setFont(address_font)
            painter.setPen(link)
            painter.drawText(
                QRect(footer.left(), footer.top(), address_width, footer.height()),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(tile.address, Qt.TextElideMode.ElideRight, address_width),
            )
            arrow = get_cached_qta_pixmap("fa5s.external-link-alt", color=link.name(), size=10)
            painter.drawPixmap(footer.left() + address_width + 6, footer.center().y() - 5, arrow)
        painter.restore()

    def _paint_promo_icons(self, painter: QPainter, rect: QRect, text_left: int, tile: DnsTile, tokens, dark: bool) -> int:
        """Значки сервисов у правого края; возвращает правую границу текста.

        Текст важнее: значков рисуется столько, сколько помещается рядом с целым пояснением.
        """
        right = rect.right() - self._PAD
        step = self._PROMO_ICON_BOX + self._PROMO_ICON_GAP
        text_width = QFontMetrics(getFont(12)).horizontalAdvance(tile.note) + 4
        room = right - text_left - text_width - 16
        count = min(len(tile.icons), max(0, (room + self._PROMO_ICON_GAP) // step))
        if count <= 0:
            return right
        half = self._PROMO_ICON_BOX / 2
        left = right - count * step + self._PROMO_ICON_GAP
        for position, (icon_name, icon_color) in enumerate(tile.icons[:count]):
            color = badge_color(icon_color, tokens, dark)
            center = QPointF(left + position * step + half, rect.center().y() + 0.5)
            back = QColor(color)
            back.setAlpha(46 if dark else 34)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(back)
            painter.drawEllipse(center, half, half)
            icon = profile_icon_pixmap(icon_name, color=color.name(), size=self._PROMO_ICON)
            painter.drawPixmap(
                int(center.x() - self._PROMO_ICON / 2), int(center.y() - self._PROMO_ICON / 2), icon
            )
        return left - 16

    @staticmethod
    def _paint_text(painter: QPainter, area: QRect, text: str, *, size: int, color: QColor, weight=QFont.Weight.Normal) -> None:
        if not text or area.width() <= 8:
            return
        font = getFont(size, weight)
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(
            area,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, area.width()),
        )

    def _on_flash_value(self, value) -> None:
        for key in list(self._flash):
            self._flash[key] = float(value)
            index = self._index_of(key)
            if index >= 0:
                self.update(self._rects[index])

    def _on_flash_finished(self) -> None:
        keys, self._flash = list(self._flash), {}
        for key in keys:
            index = self._index_of(key)
            if index >= 0:
                self.update(self._rects[index])

    # ── мышь и клавиатура ────────────────────────────────────

    def _on_promo_link(self, index: int, point: QPoint | None) -> bool:
        return point is not None and 0 <= index < len(self._tiles) and self._tiles[index].kind == "promo" and self._promo_link.contains(point)

    def _activate(self, index: int, point: QPoint | None = None) -> None:
        if not (0 <= index < len(self._tiles)) or not self._tiles[index].clickable:
            return
        self._set_cursor(index)
        tile = self._tiles[index]
        if tile.kind == "add":
            self.add_clicked.emit()
            return
        if self._on_promo_link(index, point):
            self.promo_clicked.emit()
            return
        self.activated.emit(tile.choice or tile.key)

    def _request_context_menu(self, index: int, global_pos: QPoint) -> bool:
        if not (0 <= index < len(self._tiles)) or not self._tiles[index].custom:
            return False
        self._set_cursor(index)
        self.context_menu_wanted.emit(self._tiles[index].key, global_pos)
        return True

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            index = self.index_at(event.position().toPoint())
            if index >= 0:
                self._pressed = index
                self.update(self._rects[index])
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        point = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton:
            pressed, self._pressed = self._pressed, -1
            if 0 <= pressed < len(self._rects):
                self.update(self._rects[pressed])
            index = self.index_at(point)
            if index == pressed:
                self._activate(index, point)
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            if self._request_context_menu(self.index_at(point), self.mapToGlobal(point)):
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        index = self.index_at(event.position().toPoint())
        self._set_hover(index)
        self.setCursor(Qt.CursorShape.PointingHandCursor if index >= 0 else Qt.CursorShape.ArrowCursor)
        tip = self._tiles[index].tooltip if index >= 0 else ""
        if self._on_promo_link(index, event.position().toPoint()):
            tip = "Открыть сайт сервера в браузере: работает ли он сейчас и что открывает"
        set_area_tooltip(self, tip)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._set_hover(-1)
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        if self._key_at(self._cursor) == "":
            selected = [index for index, tile in enumerate(self._tiles) if tile.selected]
            clickable = self._clickable()
            # Прокручиваем к плитке, только если сюда пришли с клавиатуры. Иначе
            # фокус, перескочивший сам (например, с выключенной кнопки), увёл бы страницу.
            by_keyboard = event.reason() in (
                Qt.FocusReason.TabFocusReason,
                Qt.FocusReason.BacktabFocusReason,
                Qt.FocusReason.ShortcutFocusReason,
            )
            self._set_cursor(selected[0] if selected else (clickable[0] if clickable else -1), reveal=by_keyboard)
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        if 0 <= self._cursor < len(self._rects):
            self.update(self._rects[self._cursor])
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        clickable = self._clickable()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._activate(self._cursor)
            event.accept()
            return
        menu_key = key == Qt.Key.Key_Menu or (
            key == Qt.Key.Key_F10 and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        )
        if menu_key and 0 <= self._cursor < len(self._rects):
            anchor = self.mapToGlobal(self._rects[self._cursor].bottomLeft() + QPoint(12, -12))
            if self._request_context_menu(self._cursor, anchor):
                event.accept()
                return
        steps = {
            Qt.Key.Key_Right: 1,
            Qt.Key.Key_Left: -1,
            Qt.Key.Key_Down: self._columns,
            Qt.Key.Key_Up: -self._columns,
        }
        if key in steps and clickable:
            position = clickable.index(self._cursor) if self._cursor in clickable else 0
            position = min(max(position + steps[key], 0), len(clickable) - 1)
            self._set_cursor(clickable[position])
            event.accept()
            return
        if key in (Qt.Key.Key_Home, Qt.Key.Key_End) and clickable:
            self._set_cursor(clickable[0] if key == Qt.Key.Key_Home else clickable[-1])
            event.accept()
            return
        super().keyPressEvent(event)

    def _set_hover(self, index: int) -> None:
        if index == self._hover:
            return
        old, self._hover = self._hover, index
        for value in (old, index):
            if 0 <= value < len(self._rects):
                self.update(self._rects[value])

    def _set_cursor(self, index: int, *, reveal: bool = True) -> None:
        if index == self._cursor:
            return
        old, self._cursor = self._cursor, index
        for value in (old, index):
            if 0 <= value < len(self._rects):
                self.update(self._rects[value])
        self._sync_accessibility()
        if reveal and 0 <= index < len(self._rects):
            self._ensure_visible(index)

    def _sync_accessibility(self) -> None:
        if 0 <= self._cursor < len(self._tiles):
            description = tile_accessible_text(self._tiles[self._cursor], self._texts)
        else:
            description = self._texts.grid_description
        set_control_accessibility(self, name=self._texts.grid_name, description=description)

    def _ensure_visible(self, index: int) -> None:
        """Прокручивает страницу к плитке под клавиатурным курсором."""
        rect = self._rects[index]
        parent = self.parentWidget()
        while parent is not None and not hasattr(parent, "ensureVisible"):
            parent = parent.parentWidget()
        if parent is None or not hasattr(parent, "widget") or parent.widget() is None:
            return
        center = self.mapTo(parent.widget(), rect.center())
        parent.ensureVisible(center.x(), center.y(), 0, rect.height() // 2 + self.GAP)


__all__ = [
    "ADD_TILE_KEY",
    "PROMO_TILE_KEY",
    "DnsProviderGrid",
    "DnsTile",
    "GridTexts",
    "badge_color",
    "ease_out_cubic",
    "paint_glow",
    "comet_geometry",
    "paint_comet",
    "pop_scale",
    "latency_text",
    "status_color",
    "status_text",
    "tile_accessible_text",
]
