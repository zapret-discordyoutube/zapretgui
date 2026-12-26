from __future__ import annotations


class LinuxDesktop:
    """Window integration on Linux. Qt handles file drops and window state itself; the idle counter,
    the XDG portal theme and the frameless-window differences are added in the Linux integration phase."""

    def user_idle_ms(self) -> int | None:
        return None

    def uses_qt_file_drop(self) -> bool:
        return True

    def prepare_first_window(self) -> None:
        return None

    def answer_for_taskbar(self, win32_utils) -> None:
        return None

    def bind_window(self, window) -> bool:
        return False

    def take_foreground(self, window) -> None:
        return None

    def remove_window_border(self, window) -> None:
        return None

    def apply_window_accent(self, effect, window) -> None:
        return None

    def set_precise_clock(self, enabled: bool) -> None:
        return None

    def mouse_buttons_down(self) -> tuple[bool, bool]:
        return False, False

    def dropped_file_paths(self, message) -> list[str] | None:
        return None

    def create_drag_hover_detector(self, window, *, on_hover_start, on_hover_end):
        return None  # Qt delivers drag-enter events to a normal window

    def handle_native_event(self, window, message) -> bool:
        return False

    def cloak_until_painted(self, window):
        return None

    def install_theme_watcher(self, app, window):
        from platforms.linux.system_theme import install_system_theme_watcher

        return install_system_theme_watcher(app, window)
