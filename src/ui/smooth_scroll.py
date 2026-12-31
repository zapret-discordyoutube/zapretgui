from __future__ import annotations

import time
import weakref
from utils.hidden_errors import hidden_error


_EDITOR_SMOOTH_SCROLL_PROPERTY = "zapretEditorSmoothScrollTarget"

# Все живые qfluentwidgets-виджеты с механикой плавной прокрутки.
# Наполняется глобальным патчем install_global_smooth_scroll_policy().
_managed_scroll_widgets: weakref.WeakSet = weakref.WeakSet()
_global_policy_installed = False


def _resolve_smooth_mode(enabled: bool):
    from qfluentwidgets.common.smooth_scroll import SmoothMode

    return SmoothMode.COSINE if enabled else SmoothMode.NO_SMOOTH


def _apply_mode_to_delegate(delegate, enabled: bool) -> None:
    """Применяет режим прокрутки к SmoothScrollDelegate/SmoothScroll qfluentwidgets."""
    if delegate is None:
        return

    try:
        from PyQt6.QtCore import Qt

        mode = _resolve_smooth_mode(enabled)
    except Exception:
        hidden_error()
        return

    try:
        if hasattr(delegate, "useAni"):
            if not hasattr(delegate, "_zapret_base_use_ani"):
                delegate._zapret_base_use_ani = bool(delegate.useAni)
            delegate.useAni = bool(delegate._zapret_base_use_ani) if enabled else False
    except Exception:
        hidden_error()

    for smooth_attr in ("verticalSmoothScroll", "horizonSmoothScroll"):
        smooth = getattr(delegate, smooth_attr, None)
        setter = getattr(smooth, "setSmoothMode", None)
        if callable(setter):
            try:
                setter(mode)
            except Exception:
                hidden_error()

    setter = getattr(delegate, "setSmoothMode", None)
    if callable(setter):
        try:
            setter(mode)
        except TypeError:
            try:
                setter(mode, Qt.Orientation.Vertical)
            except Exception:
                hidden_error()
        except Exception:
            hidden_error()


def apply_smooth_scroll_mode(widget, enabled: bool) -> None:
    """Применяет нужный режим плавной прокрутки к fluent-виджету."""
    try:
        from PyQt6.QtCore import Qt

        mode = _resolve_smooth_mode(enabled)

        setter = getattr(widget, "setSmoothMode", None)
        if callable(setter):
            try:
                setter(mode, Qt.Orientation.Vertical)
            except TypeError:
                setter(mode)
            except Exception:
                hidden_error()

        for delegate_attr in (
            "scrollDelegate",
            "scrollDelagate",
            "delegate",
            "smoothScroll",
            "_presets_scroll_delegate",
            "_smooth_scroll_delegate",
        ):
            _apply_mode_to_delegate(getattr(widget, delegate_attr, None), enabled)
    except Exception:
        hidden_error()


def _register_managed_scroll_widget(widget) -> None:
    try:
        _managed_scroll_widgets.add(widget)
    except Exception:
        hidden_error()


def iter_managed_smooth_scroll_widgets() -> tuple:
    """Возвращает снимок всех живых виджетов с плавной прокруткой qfluentwidgets."""
    try:
        from PyQt6 import sip

        return tuple(widget for widget in _managed_scroll_widgets if not sip.isdeleted(widget))
    except Exception:
        hidden_error()
        return ()


# Сколько шагов анимации разрешено пройти за один тик, если окно не успевало.
_FRAME_SKIP_MAX_STEPS = 8


def install_frame_skipping(engine_cls) -> None:
    """Учит шаговый движок плавной прокрутки не отставать, когда кадры тяжёлые.

    Движок qfluentwidgets делает фиксированное число шагов (на один поворот
    колеса — 24), по одному на тик таймера, и каждый шаг перерисовывает список
    целиком. Если перерисовка дольше тика, тики опаздывают, а «долги» не
    возвращаются: прокрутка растягивается и тянется, а быстрое «туда-сюда»
    копит очередь. Теперь за тик проходится столько шагов, сколько реально
    прошло времени (не больше _FRAME_SKIP_MAX_STEPS): путь и длительность те же,
    а на слабом или занятом компьютере лишние промежуточные кадры пропускаются.
    Когда кадры укладываются в тик, поведение прежнее — по одному шагу."""
    if engine_cls.__dict__.get("_zapret_frame_skipping"):
        return
    original_smooth_move = engine_cls._smoothMove

    def _get_total_delta(self) -> float:
        now = time.monotonic()
        last = self.__dict__.get("_zapret_last_tick")
        self._zapret_last_tick = now
        steps = 1
        if last is not None and self.fps > 0:
            steps = int(round((now - last) * self.fps))
            steps = max(1, min(_FRAME_SKIP_MAX_STEPS, steps))
        total = 0.0
        for _ in range(steps):
            for item in self.stepsLeftQueue:
                total += self._subDelta(item[0], item[1])
                item[1] -= 1
            while self.stepsLeftQueue and self.stepsLeftQueue[0][1] == 0:
                self.stepsLeftQueue.popleft()
            if not self.stepsLeftQueue:
                break
        return total

    def _smooth_move(self) -> None:
        original_smooth_move(self)
        if not self.stepsLeftQueue:
            # Таймер остановлен: следующая прокрутка начнётся с одного шага.
            self._zapret_last_tick = None

    engine_cls._getTotalDelta = _get_total_delta
    engine_cls._smoothMove = _smooth_move
    engine_cls._zapret_frame_skipping = True


def install_dead_scroll_bar_guard(scroll_bar_cls) -> None:
    """Полоса прокрутки прячется через 0,2 с после ухода мыши; страницу за это время могли закрыть.

    Тогда её части уже удалены, и отложенный вызов падал с «wrapped C/C++ object of type QPropertyAnimation has been
    deleted» (отчёт 22.0.1.98): человек видел сообщение об ошибке."""
    from PyQt6 import sip

    def guarded(original):
        def call(self):
            parts = (self, self.groove, self.handle)
            if any(sip.isdeleted(part) for part in parts) or any(sip.isdeleted(part.opacityAni) for part in parts[1:]):
                return None
            return original(self)

        return call

    for name in ("expand", "collapse"):
        setattr(scroll_bar_cls, name, guarded(getattr(scroll_bar_cls, name)))


def install_global_smooth_scroll_policy() -> None:
    """Глобально патчит qfluentwidgets: каждый виджет с плавной прокруткой при
    создании регистрируется в реестре и сразу получает текущую настройку.

    Это единая точка вместо локального применения на каждой странице: лениво
    создаваемые страницы, диалоги и меню тоже подчиняются настройке.
    """
    global _global_policy_installed
    if _global_policy_installed:
        return

    try:
        from qfluentwidgets.common.smooth_scroll import FixedStepSmoothScrollEngine, SmoothScroll
        from qfluentwidgets.components.widgets.scroll_bar import ScrollBar, SmoothScrollDelegate
    except Exception:
        hidden_error()
        return

    install_dead_scroll_bar_guard(ScrollBar)
    install_frame_skipping(FixedStepSmoothScrollEngine)

    original_smooth_scroll_init = SmoothScroll.__init__

    def _smooth_scroll_init(self, widget, *args, **kwargs):
        original_smooth_scroll_init(self, widget, *args, **kwargs)
        try:
            _register_managed_scroll_widget(widget)
            if not is_editor_smooth_scroll_target(widget):
                _apply_mode_to_delegate(self, get_page_smooth_scroll_enabled())
        except Exception:
            hidden_error()

    original_delegate_init = SmoothScrollDelegate.__init__

    def _delegate_init(self, parent, *args, **kwargs):
        original_delegate_init(self, parent, *args, **kwargs)
        try:
            _register_managed_scroll_widget(parent)
            if not is_editor_smooth_scroll_target(parent):
                _apply_mode_to_delegate(self, get_page_smooth_scroll_enabled())
        except Exception:
            hidden_error()

    SmoothScroll.__init__ = _smooth_scroll_init
    SmoothScrollDelegate.__init__ = _delegate_init
    _global_policy_installed = True


def mark_as_editor_smooth_scroll_target(widget) -> None:
    """Помечает виджет как редактор, который должен жить по отдельной настройке."""
    try:
        widget.setProperty(_EDITOR_SMOOTH_SCROLL_PROPERTY, True)
    except Exception:
        hidden_error()

    try:
        setattr(widget, "_zapret_editor_smooth_scroll_target", True)
    except Exception:
        hidden_error()


def is_editor_smooth_scroll_target(widget) -> bool:
    """Проверяет, что виджет относится именно к текстовым редакторам."""
    try:
        prop_value = widget.property(_EDITOR_SMOOTH_SCROLL_PROPERTY)
        if prop_value is not None:
            return bool(prop_value)
    except Exception:
        hidden_error()

    return bool(getattr(widget, "_zapret_editor_smooth_scroll_target", False))


def get_page_smooth_scroll_enabled() -> bool:
    """Читает обычную настройку плавной прокрутки страниц и списков."""
    try:
        from settings.appearance import peek_warmed_smooth_scroll_enabled

        return bool(peek_warmed_smooth_scroll_enabled())
    except Exception:
        hidden_error()
        return False


def get_editor_smooth_scroll_enabled() -> bool:
    """Читает пользовательскую настройку плавной прокрутки редакторов."""
    try:
        from settings.appearance import peek_warmed_editor_smooth_scroll_enabled

        return bool(peek_warmed_editor_smooth_scroll_enabled())
    except Exception:
        hidden_error()
        return False


def get_effective_editor_smooth_scroll_enabled(preference: bool | None = None) -> bool:
    """Возвращает итоговый флаг редакторов с учётом мастер-настройки анимаций."""
    try:
        from settings.appearance import peek_warmed_animations_enabled

        animations_enabled = bool(peek_warmed_animations_enabled())
    except Exception:
        hidden_error()
        animations_enabled = False

    if preference is None:
        preference = get_editor_smooth_scroll_enabled()

    return bool(animations_enabled) and bool(preference)


def apply_page_smooth_scroll_preference(widget) -> None:
    """Применяет обычную настройку прокрутки страниц к виджету."""
    apply_smooth_scroll_mode(widget, get_page_smooth_scroll_enabled())


def apply_editor_smooth_scroll_preference(widget, enabled: bool | None = None) -> None:
    """Применяет настройку прокрутки редакторов к конкретному текстовому полю."""
    mark_as_editor_smooth_scroll_target(widget)
    apply_smooth_scroll_mode(widget, get_effective_editor_smooth_scroll_enabled(enabled))
