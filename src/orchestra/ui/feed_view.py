"""Лента «Что происходит» как список с моделью: новые строки вставляются сверху, рисуются только видимые.

Строка одна и короткая (owner 2026-12-17: «много текста, мусорно… вместо текста давай иконки»):
цветная полоска и иконка события, время, сервер полным именем, метка IPv6, протокол, программа, стратегия,
секундомер (время ответа, у звонка — трубка и пинг), стрелка (сколько пришло), счёт и конец строки: причина
неудачи, скорость или что случилось. Лишняя ширина окна достаётся имени сервера, а не стратегии; в узком окне
сначала уходит объём, потом время ответа (owner 2026-12-22: «при расширении нужно домен растягивать, а не
стратегию», «больше данных показывать через значки, чтобы всё влезало»). Остальное — во всплывающей подсказке.
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, QSortFilterProxyModel, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter
from PyQt6.QtWidgets import QAbstractItemView, QStyle, QStyledItemDelegate
from qfluentwidgets import Action, FluentIcon, ListView, RoundMenu

from orchestra.event_view import FeedLine, matches
from orchestra.native_events import site_label, site_name
from orchestra.ui.background import Background

FEED_MAX_ROWS = 2000
LINE_ROLE = Qt.ItemDataRole.UserRole

# the verdict as an icon instead of a word
_KIND_ICON = {
    "success": FluentIcon.ACCEPT,
    "fail": FluentIcon.CLOSE,
    "lock": FluentIcon.PIN,
    "unlock": FluentIcon.UNPIN,
    "dpi_changed": FluentIcon.SYNC,
    "reset": FluentIcon.DELETE,
    "choose": FluentIcon.RIGHT_ARROW,
    "unreach": FluentIcon.REMOVE_FROM,
    "dns_forged": FluentIcon.FINGERPRINT,
    "addr_blocked": FluentIcon.MUTE,
    "addr_fallback": FluentIcon.ROTATE,
    "faster": FluentIcon.SPEED_HIGH,
    "late": FluentIcon.RETURN,
    "storm": FluentIcon.MEGAPHONE,
    "torrent": FluentIcon.SHARE,
    "direct": FluentIcon.SEND,
    "peers": FluentIcon.PEOPLE,
    "server": FluentIcon.SEARCH,
    "refused": FluentIcon.SKIP_FORWARD,
    "srv_refuses": FluentIcon.REMOVE,
    "browser_refuses": FluentIcon.CERTIFICATE,
    "line_down": FluentIcon.WIFI,
    "line_up": FluentIcon.WIFI,
    "provider_down": FluentIcon.GLOBE,
    "provider_up": FluentIcon.GLOBE,
    "rest": FluentIcon.MUTE,
    "rest_over": FluentIcon.WIFI,
    "portal": FluentIcon.SHOPPING_CART,
    "portal_over": FluentIcon.SHOPPING_CART,
    "tunnel": FluentIcon.VPN,
    "tunnel_over": FluentIcon.VPN,
    "relock": FluentIcon.PIN,
    "part": FluentIcon.TILES,
    "hung": FluentIcon.CUT,
    "resumed": FluentIcon.PLAY,
    "chat_end": FluentIcon.PHONE,
    "unjudged": FluentIcon.QUESTION,
}
_WAIT_ICON, _CALL_ICON, _GOT_ICON = FluentIcon.STOP_WATCH, FluentIcon.PHONE, FluentIcon.DOWNLOAD


@dataclass(frozen=True)
class Columns:
    """Ширина столбцов в точках; 0 — столбец в этом окне не помещается."""

    name: int
    app: int
    strategy: int
    wait: int
    got: int
    counts: int
    words: int


def columns(free: int, unit: int, counts: int, full: int) -> Columns:
    """Делит место после времени, значка и протокола (unit — ширина цифры, full — самого длинного имени сервера).

    Главное в строке — имя сервера: пока оно не показано целиком, вся лишняя ширина его. Числа со значками
    появляются, когда имени и стратегии уже есть где стоять, а в тесном окне первой уходит программа, потом стратегия."""
    app, words, number, plan = unit * 12, unit * 17, unit * 10, unit * 18  # words: «обрыв 17 КБ позже» целиком
    rest = free - words - counts
    if rest - app < unit * (20 + 12):
        app = 0
    rest = max(0, rest - app)
    wait = number if rest - number >= full + plan else 0
    got = number if wait and rest - 2 * number >= full + plan else 0
    rest -= wait + got
    name = min(full, max(rest - plan, round(rest * 0.65)))
    if rest < unit * (16 + 8):
        name = rest
    return Columns(name=name, app=app, strategy=rest - name, wait=wait, got=got, counts=counts, words=words)


def _tooltip(line: FeedLine) -> str:
    parts = [f"{line.host} · {line.pool_title} · {line.word}"]
    if line.site:
        parts.append(f"сервер сайта {line.site}: стратегия подбирается под этим именем")
    parts.append(" · ".join(part for part in (line.strategy, line.app, line.counts) if part))
    if line.reason:
        parts.append(line.reason)
    if line.details:
        parts.append(line.details)
    return "\n".join(part for part in parts if part)


def line_actions(line: FeedLine) -> list[tuple]:
    """Что предлагает правая кнопка: (значок, слова, действие). Действие — имя метода службы оркестратора и его аргументы, у «copy» —
    что скопировать; None — черта. Стратегия подбирается под именем сайта (``site``), а копировать люди хотят и полное имя сервера."""
    key = line.site or line.host
    if not key:
        return []
    names = dict.fromkeys(name for name in (site_name(line.name or line.host), site_name(key)) if name)
    entries: list[tuple] = [(FluentIcon.COPY, f"Скопировать {name}", ("copy", name)) for name in names]
    if line.text:
        entries.append((FluentIcon.COPY, "Скопировать строку целиком", ("copy", line.text)))
    if "/" in key:
        return entries  # собеседник без имени (подсеть адресов): стратегию под ним не закрепить
    entries.append((None, "", None))
    if line.strategy and line.pool:
        entries.append((FluentIcon.PIN, f"Закрепить {line.strategy} за {site_label(key)}", ("pin", key, line.pool, line.strategy)))
        entries.append((FluentIcon.REMOVE_FROM, f"Запретить {line.strategy} для {site_label(key)}", ("ban", key, line.pool, line.strategy)))
    if line.pool:
        entries.append((FluentIcon.SYNC, "Забыть сайт и подобрать заново", ("forget", key, line.pool)))
    entries.append((FluentIcon.REMOVE_FROM, "Не трогать сайт (белый список)", ("whitelist_add", site_name(key))))
    return entries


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
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return line.text
        if role == Qt.ItemDataRole.ToolTipRole:
            return _tooltip(line)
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
    """Одна строка: полоска, время, значок события, сервер, v6, протокол, программа, стратегия, числа, счёт, слова."""

    def __init__(self, colors_provider, parent=None) -> None:
        super().__init__(parent)
        self._colors = colors_provider
        self._icons: dict[tuple, object] = {}
        self.hover_row = -1
        self.pressed_row = -1
        self.selected_rows: set[int] = set()

    # the fluent ListView calls these on its delegate (22.0.0.10 crashed on hover without them)
    def setHoverRow(self, row: int) -> None:  # noqa: N802
        self.hover_row = int(row)

    def setPressedRow(self, row: int) -> None:  # noqa: N802
        self.pressed_row = int(row)

    def setSelectedRows(self, indexes) -> None:  # noqa: N802
        self.selected_rows = {index.row() for index in indexes}

    def setCheckedColor(self, light, dark) -> None:  # noqa: N802
        pass

    def _hover_level(self, index) -> float:
        from ui.widgets.row_hover_motion import row_hover_motion

        motion = row_hover_motion(self.parent()) if self.parent() is not None else None
        level = motion.hover_level(index) if motion is not None else None
        if level is None:
            return 1.0 if index.row() == self.hover_row else 0.0
        return float(level)

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(400, QFontMetrics(option.font).height() + 10)

    def _widths(self, metrics: QFontMetrics) -> tuple[int, int]:
        key = metrics.height(), metrics.horizontalAdvance("0")
        if getattr(self, "_widths_key", None) != key:
            from orchestra.control import POOL_TITLES

            titles = [title for title in POOL_TITLES.values() if "(" not in title]  # «UDP (прочее)» в строке — просто UDP
            self._widths_key = key
            self._widths_val = (max(metrics.horizontalAdvance(t) for t in titles) + 12 + 10,
                                metrics.horizontalAdvance("✓ 9999  ✗ 999") + 10)
        return self._widths_val

    def _name_width(self, font: QFont) -> int:
        """Сколько нужно самому длинному имени сервера видео (кэши провайдеров длиннее серверов Google)."""
        key = font.key()
        if getattr(self, "_name_key", None) != key:
            bold = QFont(font)
            bold.setBold(True)
            self._name_key, self._name_val = key, QFontMetrics(bold).horizontalAdvance("rr2---sn-gvnuxaxjvh-nbjl.googlevideo.com") + 12
        return self._name_val

    def _pixmap(self, icon: FluentIcon, color: QColor, size: int, ratio: float):
        """Готовая картинка значка: SVG рисовался заново на каждой строке при каждой перерисовке."""
        key = (icon, color.rgba(), size, ratio)
        if key not in self._icons:
            if len(self._icons) > 200:
                self._icons.clear()
            self._icons[key] = icon.icon(color=color).pixmap(QSize(size, size), ratio)
        return self._icons[key]

    def paint(self, painter: QPainter, option, index) -> None:
        line: FeedLine = index.data(Qt.ItemDataRole.UserRole)
        if line is None:
            return
        colors = self._colors()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # the chip and the stripes are the text colour made transparent: they suit any theme
        # (the theme's hover colour was solid black on Windows in 22.0.0.10)
        chip = QColor(colors.get("fg", "#ddd"))
        chip.setAlpha(34)
        r = option.rect
        # one soft tint that follows the mouse (ui.widgets.row_hover_motion), the selected row in the same tint: the
        # list's own selection flashed white and then grey when a row was opened (owner 2026-12-19)
        level = self._hover_level(index)
        if option.state & QStyle.StateFlag.State_Selected:
            level = max(level, 0.6)
        base_alpha = 10 if index.row() % 2 else 0
        alpha = round(base_alpha + (26 - base_alpha) * level)
        if alpha:
            tint = QColor(colors.get("fg", "#ddd"))
            tint.setAlpha(alpha)
            painter.fillRect(r, tint)
        tone_hex = colors.get(line.tone, colors.get("fg", "#ddd"))
        tone, muted, fg = QColor(tone_hex), QColor(colors.get("muted", "#888")), QColor(colors.get("fg", "#ddd"))
        bar = QColor(tone)
        bar.setAlpha(190)
        painter.fillRect(QRect(r.left(), r.top() + 4, 3, r.height() - 8), bar)

        base = QFont(option.font)
        fm = QFontMetrics(base)
        small = QFont(base)
        small.setPointSizeF(base.pointSizeF() * 0.88 if base.pointSizeF() > 0 else 8)
        sm = QFontMetrics(small)
        h = r.height()
        x = r.left() + 10

        def text(value: str, width: int, color: QColor, font: QFont, *, bold: bool = False, right: bool = False) -> None:
            nonlocal x
            f = QFont(font)
            f.setBold(bold)
            painter.setFont(f)
            painter.setPen(color)
            metrics = QFontMetrics(f)
            shown = metrics.elidedText(value, Qt.TextElideMode.ElideRight, max(0, width - 8))
            align = (Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
            painter.drawText(QRect(x, r.top(), max(0, width - 8), h), align, shown)
            x += width

        ratio = painter.device().devicePixelRatioF() if painter.device() is not None else 1.0

        def picture(icon: FluentIcon, color: QColor, side: int) -> None:
            painter.drawPixmap(QRect(x, r.top() + (h - side) // 2, side, side), self._pixmap(icon, color, side, ratio))

        def tag(value: str) -> int:
            """Закруглённая метка; возвращает её ширину."""
            width = sm.horizontalAdvance(value) + 12
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(chip)
            painter.drawRoundedRect(QRectF(x, r.top() + (h - sm.height() - 4) / 2, width, sm.height() + 4), 4, 4)
            painter.setFont(small)
            painter.setPen(fg)
            painter.drawText(QRect(x, r.top(), width, h), Qt.AlignmentFlag.AlignCenter, value)
            return width

        def number(icon: FluentIcon, value: str, width: int) -> None:
            nonlocal x
            if not width:
                return
            left = x
            if value:
                side = min(12, h - 10)
                picture(icon, muted, side)
                x += side + 5
                text(value, width - side - 5, muted, small)
            x = left + width

        unit = fm.horizontalAdvance("0")
        text(line.stamp, sm.horizontalAdvance("00:00:00") + 12, muted, small)
        icon = _KIND_ICON.get(line.kind)
        size = min(16, h - 8)
        if icon is not None:
            picture(icon, tone, size)
        x += size + 10
        # the protocol column fits the longest protocol name and the counts column fits "✓ 9999 ✗ 999"
        # (22.0.0.13 cut "✓ 202 …"); measured once per font
        chip_col, counts_w = self._widths(sm)
        v6_col = sm.horizontalAdvance("v6") + 12 + 6
        cols = columns(r.right() - x - v6_col - chip_col, unit, counts_w, self._name_width(base))
        text(line.name or line.host, cols.name, fg, base, bold=True)
        if line.v6:
            tag("v6")
        x += v6_col
        if line.pool_title:
            tag(line.row_pool or line.pool_title)
        x += chip_col
        # which program asked for the site: a browser, a game, Discord (owner 2026-12-19); «.exe» есть у всех
        text(line.app.removesuffix(".exe"), cols.app, muted, small)
        text(line.strategy, cols.strategy, muted, small)
        number(_CALL_ICON if line.call else _WAIT_ICON, line.wait, cols.wait)
        number(_GOT_ICON, line.got, cols.got)
        text(line.counts, cols.counts, muted, small)
        if line.short:
            text(line.short, cols.words, muted if line.short_tone == "muted" else tone, small, right=True)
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
        self._work = Background()
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # the hover follows the mouse smoothly; no focus frame on a clicked row
        from ui.widgets.row_hover_motion import attach_row_hover_motion

        attach_row_hover_motion(self)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # своя подсказка за мышью вместо системной: та показывалась белой, потом серой (владелец 2026-12-19)
        from qfluentwidgets import isDarkTheme

        from ui.widgets.follow_tip import install_follow_tip

        self._follow_tip = install_follow_tip(
            self, lambda index: index.data(Qt.ItemDataRole.ToolTipRole), colors_provider, dark=isDarkTheme
        )

    def attach_menu(self, service, tell) -> None:
        """Правая кнопка на строке: имя сайта и быстрые действия (владелец 31.12.2026). ``tell(ok, text)`` — уведомление страницы."""
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self._show_menu(pos, service, tell))

    def _show_menu(self, pos, service, tell) -> None:
        line = self.indexAt(pos).data(LINE_ROLE)
        entries = line_actions(line) if line is not None else []
        if not entries:
            return
        menu = RoundMenu(parent=self)
        for icon, text, action in entries:
            if action is None:
                menu.addSeparator()
                continue
            menu.addAction(Action(icon, text, triggered=lambda _=False, act=action: self._do(act, service, tell)))
        menu.exec(self.viewport().mapToGlobal(pos))

    def _do(self, action: tuple, service, tell) -> None:
        name, *args = action
        if name == "copy":
            QGuiApplication.clipboard().setText(args[0])
            tell(True, f"Скопировано: {args[0]}")
            return
        texts = {
            "pin": "{2} закреплена за {0}", "ban": "{2} запрещена для {0}", "forget": "{0}: подбор начнётся заново",
            "whitelist_add": "{0} в белом списке: оркестратор его не трогает",
        }
        done = texts[name].format(*args)
        self._work.run(lambda: getattr(service(), name)(*args), lambda _result: tell(True, done), lambda error: tell(False, str(error)))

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
