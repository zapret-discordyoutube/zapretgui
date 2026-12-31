from __future__ import annotations

import sys
from functools import lru_cache
from utils.hidden_errors import hidden_error


@lru_cache(maxsize=1)
def _last_input_call():
    """The structure and the calls of user_idle_ms, made once: the idle tasks ask every few seconds, and each ctypes class made
    anew is a circle of objects that only the garbage collection removes."""
    import ctypes
    from ctypes import wintypes

    class _LastInputInfo(ctypes.Structure):
        _fields_ = (("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD))

    ctypes.windll.kernel32.GetTickCount.restype = wintypes.DWORD
    return ctypes, _LastInputInfo, ctypes.windll.user32.GetLastInputInfo, ctypes.windll.kernel32.GetTickCount


class WindowsDesktop:
    """Window and system integration through Windows messages and APIs.

    The helper modules sit next to this file; they are imported inside the methods so the program
    does not pay for tables it never uses (and so a failure in one cannot stop the window).
    """

    def user_idle_ms(self) -> int | None:
        if sys.platform != "win32":
            return None
        try:
            ctypes, last_input_info, get_last_input, get_tick_count = _last_input_call()
            info = last_input_info()
            info.cbSize = ctypes.sizeof(last_input_info)
            if not get_last_input(ctypes.byref(info)):
                return None
            # Both counters are 32-bit and wrap every ~49 days: take the difference modulo 2**32
            # so a wrap does not give a negative pause.
            return int((int(get_tick_count()) - int(info.dwTime)) & 0xFFFFFFFF)
        except Exception:
            hidden_error()
            return None

    def uses_qt_file_drop(self) -> bool:
        # Explorer does not pass OLE drag-and-drop into an elevated window: only WM_DROPFILES works.
        return False

    def prepare_first_window(self) -> None:
        from log.log import log

        try:
            from platforms.windows.qt_gpu_probe import skip_qt_gpu_probe

            refused = skip_qt_gpu_probe()
        except Exception as exc:
            refused = f"{type(exc).__name__}: {exc}"
        log(f"Qt спросит видеокарту при создании окна: {refused}" if refused else
            "Qt не спрашивает видеокарту при создании окна", "INFO")

    _taskbar_answers = None

    def answer_for_taskbar(self, win32_utils) -> None:
        from platforms.windows.taskbar_answers import answer_for_taskbar

        self._taskbar_answers = answer_for_taskbar(win32_utils)

    def bind_window(self, window) -> bool:
        from platforms.windows.file_drop import enable_windows_file_drop
        from platforms.windows.screen_presence import register_screen_presence_notifications

        if self._taskbar_answers is not None:
            self._taskbar_answers.note_window(window.winId())
        enabled = enable_windows_file_drop(window)
        # The same handle receives "session locked" and "display off": animations stop drawing into the void.
        register_screen_presence_notifications(window)
        return enabled

    def take_foreground(self, window) -> None:
        import ctypes

        try:
            ctypes.windll.user32.SetForegroundWindow(int(window.winId()))
        except Exception:
            hidden_error()  # the menu works without it, it only does not close by a click past it

    def remove_window_border(self, window) -> None:
        import ctypes

        try:
            hwnd = int(window.winId())
            if hwnd:
                color = ctypes.c_uint(0xFFFFFFFE)  # DWMWA_COLOR_NONE for DWMWA_BORDER_COLOR
                ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), ctypes.c_uint(34), ctypes.byref(color), ctypes.sizeof(color))
        except Exception:
            hidden_error()  # Windows before 11 does not know this attribute

    def apply_window_accent(self, effect, window) -> None:
        from ctypes import pointer

        effect.SetWindowCompositionAttribute(int(window.winId()), pointer(effect.winCompAttrData))

    def set_precise_clock(self, enabled: bool) -> None:
        import ctypes

        try:
            (ctypes.windll.winmm.timeBeginPeriod if enabled else ctypes.windll.winmm.timeEndPeriod)(1)
        except Exception:
            hidden_error()  # the waits only get longer

    def mouse_buttons_down(self) -> tuple[bool, bool]:
        import ctypes

        try:
            state = ctypes.windll.user32.GetAsyncKeyState
            return bool(state(0x01) & 0x8000), bool(state(0x02) & 0x8000)
        except Exception:
            hidden_error()
            return False, False

    def dropped_file_paths(self, message) -> list[str] | None:
        from platforms.windows.file_drop import windows_dropped_file_paths

        return windows_dropped_file_paths(message)

    def create_drag_hover_detector(self, window, *, on_hover_start, on_hover_end):
        from platforms.windows.drag_hover_detector import WindowsDragHoverDetector

        return WindowsDragHoverDetector(window, on_hover_start=on_hover_start, on_hover_end=on_hover_end)

    def handle_native_event(self, window, message) -> bool:
        from platforms.windows.file_drop import WM_DROPFILES
        from platforms.windows.native_commands import (
            WM_SYSCOMMAND,
            handle_native_minimize_command,
            is_native_minimize_command,
            is_native_restore_command,
        )
        from platforms.windows.screen_presence import (
            SCREEN_PRESENCE_MESSAGES,
            handle_native_screen_presence,
            native_message_id,
        )

        # Every Windows message of the window comes through here: parse the structure once,
        # then look only at our own numbers.
        message_id = native_message_id(message)
        if message_id == WM_DROPFILES:
            from ui.window_preset_file_drop import handle_native_preset_file_drop

            return bool(handle_native_preset_file_drop(window, message))
        if message_id == WM_SYSCOMMAND:
            if is_native_restore_command(message):
                window._note_return_intent()
            elif is_native_minimize_command(message):
                window._note_away_intent()
            return bool(
                handle_native_minimize_command(
                    window,
                    message,
                    minimize_to_tray_enabled=window._minimize_to_tray_enabled,
                )
            )
        if message_id in SCREEN_PRESENCE_MESSAGES:
            handle_native_screen_presence(message)
        return False

    def cloak_until_painted(self, window):
        from platforms.windows.first_frame import cloak_until_painted

        return cloak_until_painted(window)

    def install_theme_watcher(self, app, window):
        from platforms.windows.system_theme import install_windows_system_theme_watcher

        return install_windows_system_theme_watcher(app, window)
