"""start, stop, restart, exit: the switch as the button of the core (winws_runtime.launch_control), plus waiting for the result."""

from __future__ import annotations

import threading
import time

from cli.model import EXIT_TIMEOUT, Command, CommandCall, CommandFailed, CommandResult

DEFAULT_TIMEOUT_S = 60.0
# The switch accepted the command, and no phase followed for this long: the start was refused before it began.
NO_REACTION_S = 8.0
POLL_S = 0.1
# «running» is seen a moment before the start itself ends; a command given in that moment would meet a half-made start.
SETTLE_S = 5.0
EXIT_HEAD_START_S = 0.3


class PhaseWatch:
    """Every phase since the command, even one that lasted less than a poll."""

    def __init__(self, core) -> None:
        self._core = core
        self._lock = threading.Lock()
        self._phases: list[str] = []
        self._last_at = time.monotonic()
        self._unsubscribe = core.ui_state.subscribe(self._on_change, fields={"launch_phase"})

    def _on_change(self, state, _changed) -> None:
        with self._lock:
            self._phases.append(str(state.launch_phase or "").strip().lower())
            self._last_at = time.monotonic()

    def quiet_s(self) -> float:
        with self._lock:
            return time.monotonic() - self._last_at

    def phases(self) -> list[str]:
        with self._lock:
            return list(self._phases)

    def close(self) -> None:
        self._unsubscribe()


def _state_data(core) -> dict:
    state = core.ui_state.snapshot()
    return {
        "phase": str(state.launch_phase or ""),
        "running": bool(state.launch_running),
        "last_error": str(state.launch_last_error or ""),
        "status_message": str(state.last_status_message or ""),
    }


def _reason(data: dict) -> str:
    return data["last_error"] or data["status_message"] or "причина не названа, посмотрите журнал (log)"


def _old_stop(phases: list[str]) -> bool:
    """«stopped» before any «starting» is the end of the bypass that was still closing when the start was given (a mode switch,
    2026-12-25: «start» right after «mode set» said «не запустился: успешно остановлен», and the bypass came up)."""
    return phases[-1:] == ["stopped"] and "starting" not in phases


def _run_and_wait(core, call: CommandCall, action, *, goal: str, failed: frozenset[str], done_text: str, fail_text: str) -> CommandResult:
    control = core.launch_control
    timeout = DEFAULT_TIMEOUT_S if call.timeout is None else call.timeout
    watch = PhaseWatch(core)
    started = time.monotonic()
    try:
        core.in_window_thread(lambda: action(control))
        if call.has("--no-wait"):
            return CommandResult("Команда принята.", {**_state_data(core), "accepted": True})
        while True:
            waited = time.monotonic() - started
            phases = watch.phases()
            last = phases[-1] if phases else ""
            if last == goal and not (control.is_settling() and watch.quiet_s() < SETTLE_S):
                data = {**_state_data(core), "seconds": round(waited, 2), "phases": phases}
                return CommandResult(f"{done_text} за {waited:.1f} с.", data)
            waits_for_start = goal == "running" and _old_stop(phases)
            if last in failed and not waits_for_start:
                data = {**_state_data(core), "phases": phases}
                raise CommandFailed(f"{fail_text}: {_reason(data)}", data=data)
            if (not phases or waits_for_start) and watch.quiet_s() >= NO_REACTION_S and not control.is_preparing():
                data = {**_state_data(core), "phases": phases}
                raise CommandFailed(f"{fail_text}: команда не вызвала никаких действий ({_reason(data)})", data=data)
            if waited >= timeout:
                data = {**_state_data(core), "phases": phases}
                raise CommandFailed(
                    f"За {timeout:.0f} с результата нет, сейчас фаза «{data['phase']}». Возможно, программа ждёт ответа в окне.",
                    code=EXIT_TIMEOUT,
                    data=data,
                )
            time.sleep(POLL_S)
    finally:
        watch.close()


def start(core, call: CommandCall) -> CommandResult:
    if core.launch_control.phase() == "running":
        return CommandResult("Zapret уже работает.", {**_state_data(core), "already": True})
    return _run_and_wait(
        core, call, lambda control: control.start(),
        goal="running", failed=frozenset({"failed", "stopped"}), done_text="Zapret запущен", fail_text="Zapret не запустился",
    )


def stop(core, call: CommandCall) -> CommandResult:
    if core.launch_control.phase() in {"stopped", "failed"}:
        return CommandResult("Zapret уже остановлен.", {**_state_data(core), "already": True})
    return _run_and_wait(
        core, call, lambda control: control.stop(),
        goal="stopped", failed=frozenset({"running", "failed"}), done_text="Zapret остановлен", fail_text="Zapret не остановился",
    )


def restart(core, call: CommandCall) -> CommandResult:
    # «stopped» inside a restart is a step, not the end: only «failed» ends it early
    return _run_and_wait(
        core, call, lambda control: control.restart(),
        goal="running", failed=frozenset({"failed"}), done_text="Zapret перезапущен", fail_text="Zapret не перезапустился",
    )


def leave(core, call: CommandCall) -> CommandResult:
    """The answer must leave before the program does, so a caller outside gets a short head start."""
    control = core.launch_control
    stop_bypass = call.has("--stop")

    def _exit() -> None:
        control.exit_program(stop_dpi=stop_bypass)

    if call.from_window:
        core.in_window_thread(_exit)
    else:
        timer = threading.Timer(EXIT_HEAD_START_S, lambda: core.ui_state.post_to_ui_thread(_exit))
        timer.daemon = True
        timer.start()
    tail = ""
    if control.phase() == "running":
        tail = ", обход останавливается" if stop_bypass else ", обход продолжает работать"
    return CommandResult(f"Программа закрывается{tail}.", {"stop": stop_bypass})


_FLAGS = ("--no-wait",)
COMMANDS = (
    Command(("start",), "запустить обход и дождаться результата", start, flags=_FLAGS, changes=True),
    Command(("stop",), "остановить обход и дождаться остановки", stop, flags=_FLAGS, changes=True),
    Command(("restart",), "перезапустить обход", restart, flags=_FLAGS, changes=True),
    Command(("exit",), "закрыть программу (--stop: и остановить обход)", leave, flags=("--stop",), changes=True),
)
