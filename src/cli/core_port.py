"""What the commands may use of the core: public feature entries, the state and a way into the window thread."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from cli.model import EXIT_TIMEOUT, CommandFailed
from cli.window_port import WindowPort

WINDOW_THREAD_TIMEOUT_S = 15.0


@dataclass(frozen=True, slots=True)
class CliCore:
    presets: Any
    profile: Any
    runtime: Any
    ui_state: Any  # app.state_store.MainWindowStateStore: the snapshot and the subscription
    hosts: Any = None
    dns: Any = None
    dpi_settings: Any = None
    program_settings: Any = None
    telegram_proxy: Any = None
    fakes: Any = None
    blockcheck: Any = None
    orchestra: Any = None
    premium: Any = None
    logs: Any = None
    updater: Any = None
    appearance: Any = None
    window: WindowPort = field(default_factory=WindowPort)

    @property
    def launch_control(self):
        control = self.runtime.launch_control
        if control is None:
            raise CommandFailed("Программа ещё запускается, пульт запуска не готов. Повторите через пару секунд.")
        return control

    def in_window_thread(self, action: Callable[[], Any], *, timeout: float = WINDOW_THREAD_TIMEOUT_S) -> Any:
        """Runs the action where the start, the stop and their timers live, and returns its result.

        Commands arrive in their own threads. A window thread that does not answer is itself a finding: the caller gets a clear
        failure instead of a hang.
        """
        done = threading.Event()
        box: dict[str, Any] = {}
        abandoned = threading.Event()

        def _run() -> None:
            if abandoned.is_set():
                return  # the caller was already told that nothing happened
            try:
                box["value"] = action()
            except BaseException as exc:  # noqa: BLE001 - handed over to the caller
                box["error"] = exc
            finally:
                done.set()

        self.ui_state.post_to_ui_thread(_run)
        if not done.wait(timeout):
            abandoned.set()
            raise CommandFailed(
                f"Окно программы не отвечает {timeout:.0f} с: команда не выполнена.",
                code=EXIT_TIMEOUT,
                data={"window_frozen": True},
            )
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def launch_method(self) -> str:
        from settings.dpi.launch_method import get_current_launch_method

        return get_current_launch_method(default="")

    def preset_method(self, asked: str = "") -> str:
        """The asked mode (``--mode``) or the current one when it works by presets; a clear refusal otherwise."""
        from settings.mode import PRESET_LAUNCH_METHODS, is_preset_launch_method

        wanted = str(asked or "").strip().lower()
        if wanted:
            for method in PRESET_LAUNCH_METHODS:
                if wanted in {method, method.removesuffix("_mode")}:
                    return method
            raise CommandFailed(f"Нет режима «{asked}»: есть zapret1 и zapret2.")
        method = self.launch_method()
        if not is_preset_launch_method(method):
            raise CommandFailed("В текущем режиме пресетов нет: команда работает в режимах Zapret 1 и Zapret 2.")
        return method


__all__ = ["CliCore", "WINDOW_THREAD_TIMEOUT_S"]
