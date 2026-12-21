"""Ошибка библиотеки рамки окна при разборе системного сообщения не роняет программу."""

from types import SimpleNamespace
from unittest.mock import patch


class _Refused(Exception):
    pass


class _Frameless:
    def nativeEvent(self, event_type, message):
        # pywintypes.error (5, 'GetCursorPos', 'Отказано в доступе.') while the secure desktop is up
        raise _Refused(5, "GetCursorPos", "Отказано в доступе.")


def test_refused_cursor_position_is_left_to_qt_not_an_uncaught_exception():
    # auto reports 2026-12-21: «UNCAUGHT EXCEPTION … pywintypes.error: (5, 'GetCursorPos', 'Отказано в доступе.')»
    from main import window_lifecycle
    from main.window_lifecycle import WindowLifecycleMixin

    class Window(WindowLifecycleMixin, _Frameless):
        pass

    platform = SimpleNamespace(desktop=SimpleNamespace(handle_native_event=lambda window, message: False))
    window_lifecycle._NATIVE_EVENT_ERRORS_SEEN.clear()
    with patch("main.window_lifecycle.current_platform", lambda: platform), patch(
        "main.window_lifecycle.log"
    ) as log:
        assert Window().nativeEvent(b"windows_generic_MSG", 0) == (False, 0)
        assert Window().nativeEvent(b"windows_generic_MSG", 0) == (False, 0)

    assert len(log.call_args_list) == 1  # once per kind of error, not on every message
    assert "GetCursorPos" in log.call_args.args[0]
