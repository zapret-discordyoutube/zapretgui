"""Переезд активной строки в списке: акцентный бегунок скользит к новой строке.

Помощник подключается к готовому списку (QListView/QListWidget) и следит за
ролью «активна» в модели. Когда активной становится другая строка:
- по левому краю списка едет короткая акцентная капсула со свечением и
  тающим «хвостом» — сразу видно, что это движение, а не сбой отрисовки;
- подсветка старой строки плавно гаснет, а новая строка «закрашивается»
  подсветкой слева направо (это рисует сам delegate, под текстом);
- капсула пружинит на новой строке, значок строки подпрыгивает.

При полной перестройке списка (фильтр, обновление) ничего не анимируется.
В покое помощник ничего не рисует и таймеров не держит.
"""

from __future__ import annotations

import math

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QPersistentModelIndex, QPoint, QRect, QRectF, Qt, QTimer, QVariantAnimation
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter
from PyQt6.QtWidgets import QWidget

from ui.animation_policy import are_live_animations_enabled
from ui.widgets.stable_center import center_y as stable_center_y
from utils.qt_signal_links import SignalLinks
from utils.hidden_errors import hidden_error


SLIDE_DURATION_MS = 380
BOUNCE_DURATION_MS = 380
# Доля общего времени, отведённая на переезд; остальное — прыжок значка.
_SLIDE_SHARE = SLIDE_DURATION_MS / (SLIDE_DURATION_MS + BOUNCE_DURATION_MS)
# С этого момента row_residual() старой строки равен нулю (см. row_residual).
_LEAVING_SETTLED_AT = _SLIDE_SHARE * 0.8
# Запас слоя вокруг пути капсулы: по горизонтали — свечение и сглаживание, по
# вертикали — хвост (до 36 точек), вытягивание капсулы в полёте и свечение.
_TRAVEL_MARGIN_X = 12
_TRAVEL_MARGIN_Y = 50
_MOTION_ATTR = "_zapret_active_row_motion"


def _ease_out_cubic(t: float) -> float:
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out_cubic(t: float) -> float:
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _with_alpha(color: QColor, alpha: float) -> QColor:
    result = QColor(color)
    result.setAlphaF(max(0.0, min(1.0, alpha)) * color.alphaF())
    return result


class _MotionOverlay(QWidget):
    """Прозрачный слой над строками списка; мышь проходит насквозь."""

    def __init__(self, motion: "ActiveRowMotion", parent: QWidget) -> None:
        super().__init__(parent)
        self._motion = motion
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802
        _ = event
        self._motion.paint_overlay(self)


class ActiveRowMotion(QObject):
    def __init__(
        self,
        view,
        active_role: int,
        *,
        marker_inset: int = 6,
        row_rect_fn=None,
        static_marker: bool = True,
    ) -> None:
        super().__init__(view)
        self._view = view
        self._active_role = int(active_role)
        self._marker_inset = int(marker_inset)
        self._row_rect_fn = row_rect_fn
        # Есть ли у активной строки своя постоянная полоска. Если нет (список
        # пресетов), капсула после приземления тает.
        self._static_marker = bool(static_marker)
        self._active = QPersistentModelIndex()
        self._landing = QPersistentModelIndex()
        self._leaving = QPersistentModelIndex()
        self._from_rect = QRect()
        # Где капсула была нарисована в прошлом кадре (поле слоя, в точках экрана).
        self._drawn_strip = QRect()
        # Старая строка уже погасла и больше не меняется до конца анимации.
        self._leaving_done = False
        self._t = 0.0
        self._check_scheduled = False
        self._model = None
        self._model_links = SignalLinks()

        self._overlay = _MotionOverlay(self, view.viewport())
        view.viewport().installEventFilter(self)

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(SLIDE_DURATION_MS + BOUNCE_DURATION_MS)
        self._anim.valueChanged.connect(self._on_value)
        self._anim.finished.connect(self._on_finished)

        self._bind_model(view.model())

    # ---- модель --------------------------------------------------------

    def _bind_model(self, model) -> None:
        if model is self._model:
            return
        self._model_links.disconnect_all()
        self._model = model
        if model is None:
            return
        for signal, slot in self._model_connections():
            self._model_links.connect(signal, slot)
        self._rescan_without_animation()

    def _model_connections(self):
        model = self._model
        return (
            (model.dataChanged, self._on_data_changed),
            (model.modelReset, self._rescan_without_animation),
            (model.rowsInserted, self._on_rows_changed),
            (model.rowsRemoved, self._on_rows_changed),
            (model.layoutChanged, self._rescan_without_animation),
        )

    def _find_active(self) -> QPersistentModelIndex:
        model = self._model
        if model is None:
            return QPersistentModelIndex()
        for row in range(model.rowCount()):
            index = model.index(row, 0)
            if bool(index.data(self._active_role)):
                return QPersistentModelIndex(index)
        return QPersistentModelIndex()

    def _rescan_without_animation(self, *args) -> None:
        _ = args
        if not self._alive():
            return
        self._stop()
        self._active = self._find_active()

    def _on_rows_changed(self, *args) -> None:
        _ = args
        if not self._alive():
            return
        # Строки добавляются по одной при перестройке списка — пересчитываем
        # один раз в конце, без анимации.
        self._stop()
        if not self._check_scheduled:
            self._check_scheduled = True
            QTimer.singleShot(0, self._rescan_after_rows_changed)

    def _rescan_after_rows_changed(self) -> None:
        self._check_scheduled = False
        if not self._alive():
            return
        self._active = self._find_active()

    def _on_data_changed(self, top_left, bottom_right, roles=()) -> None:
        _ = (top_left, bottom_right)
        if roles and self._active_role not in [int(role) for role in roles]:
            return
        if not self._check_scheduled:
            # Старая строка гаснет и новая загорается двумя сигналами подряд —
            # смотрим на итог один раз.
            self._check_scheduled = True
            QTimer.singleShot(0, self._check_active_change)

    def _check_active_change(self) -> None:
        self._check_scheduled = False
        if not self._alive():
            return
        previous = self._active
        current = self._find_active()
        self._active = current
        if not previous.isValid() or not current.isValid() or previous == current:
            return
        self._start(previous, current)

    # ---- анимация ------------------------------------------------------

    def _row_rect(self, index) -> QRect:
        rect = self._view.visualRect(self._model.index(index.row(), 0))
        if self._row_rect_fn is not None:
            rect = self._row_rect_fn(rect)
        return rect

    def _start(self, previous: QPersistentModelIndex, current: QPersistentModelIndex) -> None:
        if not are_live_animations_enabled() or not self._view.isVisible():
            return
        window = self._view.window()
        if window is not None and window.isMinimized():
            return
        # Слой бегунка лежит поверх списка и при «сдвиге картинки» поехал бы
        # вместе с ней: на время анимации список прокручивается обычным путём.
        end_opaque_scroll = getattr(self._view, "end_opaque_scroll", None)
        if callable(end_opaque_scroll):
            end_opaque_scroll()
        self._from_rect = self._row_rect(previous)
        self._landing = current
        self._leaving = previous
        # Слой по размеру пути капсулы, а не всего списка: прозрачный слой при
        # появлении и исчезновении перерисовывает всё, что под ним.
        self._overlay.setGeometry(self._travel_area())
        self._overlay.show()
        self._overlay.raise_()
        self._anim.stop()
        self._t = 0.0
        self._drawn_strip = QRect()
        self._leaving_done = False
        self._anim.start()

    def _travel_area(self) -> QRect:
        """Прямоугольник, по которому едет капсула: от старой строки до новой."""
        source, target = self._from_rect, self._row_rect(self._landing)
        inset = self._marker_inset
        area = QRect(
            QPoint(
                min(source.left(), target.left()) + inset - _TRAVEL_MARGIN_X,
                min(source.top(), target.top()) - _TRAVEL_MARGIN_Y,
            ),
            QPoint(
                max(source.left(), target.left()) + inset + _TRAVEL_MARGIN_X,
                max(source.bottom(), target.bottom()) + _TRAVEL_MARGIN_Y,
            ),
        )
        return area.intersected(self._view.viewport().rect())

    def _stop(self) -> None:
        if self._anim.state() != QVariantAnimation.State.Stopped:
            self._anim.stop()
        self._on_finished()

    def _on_value(self, value) -> None:
        try:
            self._t = float(value)
        except (TypeError, ValueError):
            return
        self._update_overlay_strip()
        # Старая строка перестаёт меняться, когда подсветка погасла: дальше её
        # не перерисовываем. Список сам решает, какие плитки рисовать, по
        # объемлющему прямоугольнику всех грязных мест, поэтому лишняя далёкая
        # строка заставляет перерисовывать всё, что лежит между ней и новой.
        leaving_settled = self._t >= _LEAVING_SETTLED_AT
        for index in (self._landing, self._leaving):
            if index is self._leaving and self._leaving_done:
                continue
            if index.isValid():
                self._view.viewport().update(self._row_rect(index).adjusted(0, -8, 0, 8))
        if leaving_settled:
            self._leaving_done = True

    def _alive(self) -> bool:
        return not (sip.isdeleted(self._overlay) or sip.isdeleted(self._view))

    def _on_finished(self) -> None:
        if not self._alive():
            # Список уже разбирается при закрытии, а модель ещё шлёт сигналы.
            return
        touched = (self._landing, self._leaving)
        self._t = 0.0
        self._landing = QPersistentModelIndex()
        self._leaving = QPersistentModelIndex()
        # Слой по размеру пути капсулы, поэтому его уход дёшев; а перерисовка
        # под ним нужна: если список прокрутили, след капсулы остался бы на экране.
        self._overlay.hide()
        if self._model is not None:
            for index in touched:
                if index.isValid():
                    self._view.viewport().update(self._row_rect(index).adjusted(0, -8, 0, 8))

    def is_running(self) -> bool:
        return self._anim.state() != QVariantAnimation.State.Stopped

    # ---- то, что спрашивает delegate -----------------------------------

    def _is_landing(self, index) -> bool:
        return (
            self._landing.isValid()
            and index is not None
            and index.isValid()
            and index.row() == self._landing.row()
            and self.is_running()
        )

    def hides_static_marker(self, index) -> bool:
        """Пока идёт переезд и приземление, у новой строки своя полоска не рисуется."""
        return self._is_landing(index)

    def row_reveal(self, index) -> float | None:
        """Насколько новая строка уже «закрашена» подсветкой (None — как обычно)."""
        if not self._is_landing(index):
            return None
        start = _SLIDE_SHARE * 0.3
        span = _SLIDE_SHARE * 0.9
        return _ease_out_cubic(max(0.0, min(1.0, (self._t - start) / span)))

    def row_residual(self, index) -> float:
        """Сколько подсветки ещё осталось у старой строки (0 — погасла)."""
        if (
            not self._leaving.isValid()
            or index is None
            or not index.isValid()
            or index.row() != self._leaving.row()
            or not self.is_running()
        ):
            return 0.0
        return 1.0 - _ease_in_out_cubic(max(0.0, min(1.0, self._t / (_SLIDE_SHARE * 0.8))))

    def icon_offset(self, index) -> float:
        """Сдвиг значка новой строки по вертикали: прыжок после приземления."""
        if not self._is_landing(index) or self._t < _SLIDE_SHARE:
            return 0.0
        t = (self._t - _SLIDE_SHARE) / (1.0 - _SLIDE_SHARE)
        return -4.0 * math.sin(math.pi * min(1.0, t / 0.6)) if t < 0.6 else 1.2 * math.sin(math.pi * (t - 0.6) / 0.4)

    # ---- отрисовка слоя ------------------------------------------------

    def _capsule_geometry(self):
        """Где и какой капсула в этот момент: (left, top, height, tail, direction, alpha).

        None — рисовать нечего. По этим числам и рисуется капсула, и считается
        полоска, которую надо перерисовать: они не могут разойтись."""
        if not self._landing.isValid():
            return None
        target = self._row_rect(self._landing)
        source = self._from_rect
        inset = self._marker_inset
        base_height = max(12.0, target.height() - inset * 2.0)
        left = target.left() + inset

        if self._t < _SLIDE_SHARE:
            p = self._t / _SLIDE_SHARE
            eased = _ease_in_out_cubic(p)
            center_y = _lerp(stable_center_y(source), stable_center_y(target), eased)
            # В списке из нескольких столбцов новая строка может стоять и сбоку.
            left = _lerp(source.left() + inset, left, eased)
            speed = math.sin(math.pi * p)
            # В полёте капсула чуть вытягивается и оставляет хвост.
            height = base_height * (1.0 + 0.35 * speed)
            tail = min(abs(stable_center_y(target) - stable_center_y(source)), 36.0) * speed
            direction = 1.0 if stable_center_y(target) >= stable_center_y(source) else -1.0
            alpha = 1.0
        else:
            q = (self._t - _SLIDE_SHARE) / (1.0 - _SLIDE_SHARE)
            center_y = float(stable_center_y(target))
            # Приземление: короткая пружинка, потом капсула становится обычной
            # полоской строки (или тает, если у строки своей полоски нет).
            height = base_height * (1.0 + 0.22 * math.sin(math.pi * min(1.0, q / 0.55)) * (1.0 - q))
            tail = 0.0
            direction = 1.0
            alpha = 1.0 if self._static_marker else max(0.0, 1.0 - q)
        return left, center_y - height / 2.0, height, tail, direction, alpha

    @staticmethod
    def _capsule_strip(geometry) -> QRect:
        """Узкая полоска, в которую укладывается капсула с хвостом и свечением."""
        left, top, height, tail, direction, _alpha = geometry
        top_edge = top - 3.0 - (tail if direction > 0 else 0.0)
        bottom_edge = top + height + 3.0 + (tail if direction <= 0 else 0.0)
        strip = QRectF(left - 3.0, top_edge, 10.0, bottom_edge - top_edge)
        # Запас на сглаживание краёв.
        return strip.toAlignedRect().adjusted(-2, -2, 2, 2)

    def _update_overlay_strip(self) -> None:
        """Перерисовывает только то, что капсула закрывала и закроет, а не весь слой.

        Слой прозрачный и лежит над всем списком: update() без области
        перерисовывал под ним каждую плитку на каждом кадре (сотни вызовов
        paint у delegate за один щелчок)."""
        geometry = self._capsule_geometry()
        strip = self._capsule_strip(geometry) if geometry is not None else QRect()
        dirty = self._drawn_strip.united(strip) if not self._drawn_strip.isNull() else strip
        self._drawn_strip = strip
        if dirty.isNull():
            self._overlay.update()
            return
        area = self._overlay.geometry()
        if not area.contains(dirty):
            # Список прокрутили во время переезда: слой дорастает до капсулы.
            self._overlay.setGeometry(area.united(dirty).intersected(self._view.viewport().rect()))
        self._overlay.update(dirty.translated(-self._overlay.pos()))

    def paint_overlay(self, overlay: QWidget) -> None:
        geometry = self._capsule_geometry()
        if geometry is None:
            return
        from ui.theme import get_theme_tokens, to_qcolor

        tokens = get_theme_tokens()
        accent = to_qcolor(tokens.accent_hex, "#5caee8")
        left, top, height, tail, direction, alpha = geometry
        center_y = top + height / 2.0

        painter = QPainter(overlay)
        # Числа капсулы — в координатах списка, а слой лежит не в его углу.
        painter.translate(-overlay.x(), -overlay.y())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)

        if tail > 1.0:
            # Хвост тает против направления движения.
            if direction > 0:
                tail_rect = QRectF(left, top - tail, 4.0, tail + height / 2.0)
                gradient = QLinearGradient(tail_rect.topLeft(), tail_rect.bottomLeft())
                gradient.setColorAt(0.0, _with_alpha(accent, 0.0))
                gradient.setColorAt(1.0, _with_alpha(accent, 0.45 * alpha))
            else:
                tail_rect = QRectF(left, center_y, 4.0, tail + height / 2.0)
                gradient = QLinearGradient(tail_rect.topLeft(), tail_rect.bottomLeft())
                gradient.setColorAt(0.0, _with_alpha(accent, 0.45 * alpha))
                gradient.setColorAt(1.0, _with_alpha(accent, 0.0))
            painter.setBrush(QBrush(gradient))
            painter.drawRoundedRect(tail_rect, 2, 2)

        # Мягкое свечение вокруг капсулы.
        painter.setBrush(_with_alpha(accent, 0.22 * alpha))
        painter.drawRoundedRect(QRectF(left - 3.0, top - 3.0, 10.0, height + 6.0), 5, 5)

        painter.setBrush(_with_alpha(accent, alpha))
        painter.drawRoundedRect(QRectF(left, top, 4.0, height), 2, 2)
        painter.end()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Resize and watched is self._view.viewport():
            self._overlay.setGeometry(self._view.viewport().rect())
        return False


def attach_active_row_motion(view, active_role: int, **kwargs) -> ActiveRowMotion:
    """Подключает переезд активной строки к списку (один раз на список)."""
    motion = view.__dict__.get(_MOTION_ATTR)
    if motion is None:
        motion = ActiveRowMotion(view, active_role, **kwargs)
        view.__dict__[_MOTION_ATTR] = motion
    return motion


def active_row_motion(view) -> ActiveRowMotion | None:
    try:
        return view.__dict__.get(_MOTION_ATTR)
    except Exception:
        hidden_error()
        return None


__all__ = ["ActiveRowMotion", "active_row_motion", "attach_active_row_motion"]
