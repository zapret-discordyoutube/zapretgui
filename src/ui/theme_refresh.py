from __future__ import annotations

import inspect
import weakref

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QTimer

from ui.theme import get_theme_tokens
from qfluentwidgets import qconfig
from utils.hidden_errors import hidden_error


def build_theme_refresh_key(tokens) -> tuple[str, str, str, str, str]:
    """Возвращает ключ актуальности локальных theme-стилей."""
    return (
        str(getattr(tokens, "theme_name", "")),
        str(getattr(tokens, "accent_hex", "")),
        str(getattr(tokens, "font_family_qss", "")),
        str(getattr(tokens, "surface_bg", "")),
        str(getattr(tokens, "surface_border", "")),
    )


class _ThemeSignalHub:
    """Одна подписка на сигналы темы на все привязки программы.

    Раньше каждая привязка сама подключалась к двум сигналам темы и к сигналу
    удаления своего виджета — три подключения на виджет. Подключение сигнала
    отпускает общий замок Python, и рядом с занятым фоновым потоком каждое
    стоит интервал переключения потоков: на странице с тридцатью привязками
    это было заметной частью её сборки (замер: 24–30 привязок на страницу).

    Здесь подключение одно на весь процесс. Привязки хранятся слабыми
    ссылками: привязка — дочерний объект своего виджета и удаляется вместе с
    ним, после чего её здесь просто нет. Отдельная подписка на удаление
    виджета для этого не нужна.
    """

    def __init__(self) -> None:
        self._bindings: weakref.WeakSet = weakref.WeakSet()
        self._connected = False

    def add(self, binding: "ThemeRefreshBinding") -> None:
        self._bindings.add(binding)
        if not self._connected:
            self._connected = True
            qconfig.themeChanged.connect(self._on_theme_signal)
            qconfig.themeColorChanged.connect(self._on_theme_signal)

    def discard(self, binding: "ThemeRefreshBinding") -> None:
        self._bindings.discard(binding)

    def __contains__(self, binding: object) -> bool:
        return binding in self._bindings

    def _on_theme_signal(self, *_args) -> None:
        for binding in tuple(self._bindings):
            if sip.isdeleted(binding):
                # Виджет удалён вместе со своей привязкой.
                self._bindings.discard(binding)
                continue
            try:
                binding._on_theme_signal()
            except RuntimeError:
                # Виджет умер прямо во время рассылки.
                self._bindings.discard(binding)


_theme_signal_hub = _ThemeSignalHub()


class ThemeRefreshBinding(QObject):
    """Единый lifecycle обновления локальных theme-зависимых стилей."""

    def __init__(
        self,
        target,
        apply_callback,
        *,
        key_builder=None,
        is_build_pending=None,
    ) -> None:
        super().__init__(target)
        self._target = target
        self._apply_callback = apply_callback
        self._key_builder = key_builder or build_theme_refresh_key
        self._is_build_pending = is_build_pending
        self._refresh_scheduled = False
        self._refresh_pending_when_hidden = False
        self._pending_force = False
        self._applying_refresh = False
        self._last_theme_key = None
        self._cleanup_in_progress = False

        try:
            target.installEventFilter(self)
        except Exception:
            hidden_error()

        # Сигналы темы привязка получает через общую рассылку: своих
        # подключений у неё нет (см. _ThemeSignalHub). Привязка удаляется
        # вместе с виджетом, и рассылка забывает её сама.
        _theme_signal_hub.add(self)

    def eventFilter(self, watched, event):  # noqa: N802 (Qt override)
        if self._cleanup_in_progress:
            return False
        try:
            if watched is self._target:
                event_type = event.type()
                if event_type in (
                    QEvent.Type.StyleChange,
                    QEvent.Type.PaletteChange,
                ):
                    self.request_refresh()
                elif event_type == QEvent.Type.Show:
                    QTimer.singleShot(0, self.flush_pending)
        except Exception:
            hidden_error()
        return super().eventFilter(watched, event)

    def invalidate(self) -> None:
        self._last_theme_key = None

    def request_refresh(self, *, force: bool = False) -> None:
        if self._cleanup_in_progress or self._target is None:
            return
        if self._applying_refresh:
            self._pending_force = self._pending_force or bool(force)
            return

        if callable(self._is_build_pending):
            try:
                if bool(self._is_build_pending()):
                    self._refresh_pending_when_hidden = True
                    self._pending_force = self._pending_force or bool(force)
                    return
            except Exception:
                hidden_error()

        try:
            if not self._target.isVisible():
                self._refresh_pending_when_hidden = True
                self._pending_force = self._pending_force or bool(force)
                return
        except Exception:
            hidden_error()

        self._pending_force = self._pending_force or bool(force)
        if self._refresh_scheduled:
            return
        self._refresh_scheduled = True
        QTimer.singleShot(0, self._apply_debounced)

    def flush_pending(self) -> None:
        if self._cleanup_in_progress:
            return
        if not self._refresh_pending_when_hidden and not self._pending_force:
            return
        self._refresh_pending_when_hidden = False
        pending_force = bool(self._pending_force)
        self._pending_force = False
        self.request_refresh(force=pending_force)

    def _target_is_dead(self) -> bool:
        if self._target is None:
            return True
        try:
            return bool(sip.isdeleted(self._target))
        except Exception:
            hidden_error()
            return False

    def _on_theme_signal(self, *_args) -> None:
        if self._cleanup_in_progress:
            return
        if self._target_is_dead():
            self.cleanup()
            return
        self.request_refresh()

    def _apply_debounced(self) -> None:
        if self._cleanup_in_progress or self._target is None:
            self._refresh_scheduled = False
            return
        if self._target_is_dead():
            self._refresh_scheduled = False
            self.cleanup()
            return
        self._refresh_scheduled = False
        force = bool(self._pending_force)
        self._pending_force = False

        if callable(self._is_build_pending):
            try:
                if bool(self._is_build_pending()):
                    self._refresh_pending_when_hidden = True
                    self._pending_force = self._pending_force or force
                    return
            except Exception:
                hidden_error()

        try:
            if not self._target.isVisible():
                self._refresh_pending_when_hidden = True
                self._pending_force = self._pending_force or force
                return
        except Exception:
            hidden_error()

        tokens = get_theme_tokens()
        theme_key = self._key_builder(tokens)
        if not force and theme_key == self._last_theme_key:
            return

        self._applying_refresh = True
        try:
            self._invoke_apply(tokens=tokens, force=force)
            self._last_theme_key = theme_key
        finally:
            self._applying_refresh = False

    def _invoke_apply(self, *, tokens, force: bool) -> None:
        callback = self._apply_callback
        try:
            signature = inspect.signature(callback)
            params = signature.parameters
        except (TypeError, ValueError):
            params = {}

        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            callback(tokens=tokens, force=force)
            return
        if "tokens" in params and "force" in params:
            callback(tokens=tokens, force=force)
            return
        if "tokens" in params:
            callback(tokens=tokens)
            return
        if "force" in params:
            callback(force=force)
            return
        callback()

    def cleanup(self) -> None:
        if self._cleanup_in_progress:
            return
        self._cleanup_in_progress = True
        self._refresh_scheduled = False
        self._refresh_pending_when_hidden = False
        self._pending_force = False

        target = self._target
        if target is not None:
            try:
                target.removeEventFilter(self)
            except Exception:
                hidden_error()

        _theme_signal_hub.discard(self)
        self._target = None


def flush_pending_theme_refreshes(root) -> int:
    """Сбрасывает отложенные theme-refresh привязки внутри видимого окна."""
    if root is None:
        return 0

    try:
        bindings = list(root.findChildren(ThemeRefreshBinding))
    except Exception:
        hidden_error()
        bindings = []

    flushed = 0
    for binding in bindings:
        try:
            binding.flush_pending()
            flushed += 1
        except Exception:
            hidden_error()
    return flushed
