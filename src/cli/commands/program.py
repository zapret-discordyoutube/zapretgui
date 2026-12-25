"""status, version, log: what is going on right now."""

from __future__ import annotations

import os
import time

from blockcheck import running_checks
from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult

PHASE_WORDS = {
    "autostart_pending": "готовится автозапуск",
    "starting": "запускается",
    "running": "работает",
    "stopping": "останавливается",
    "failed": "не запустился",
    "stopped": "остановлен",
}
LOG_LINES_DEFAULT = 50
WINWS_ROWS = 200
LOG_LINES_MAX = 5000
LOG_TAIL_BYTES = 4 * 1024 * 1024
WINDOW_ANSWER_TIMEOUT_S = 3.0


def _selected_preset(core, method: str) -> str:
    from settings.mode import is_preset_launch_method

    if not is_preset_launch_method(method):
        return ""
    return str(core.presets.get_selected_source_preset_file_name(method) or "")


def _window_answers(core) -> bool:
    try:
        core.in_window_thread(lambda: None, timeout=WINDOW_ANSWER_TIMEOUT_S)
    except CommandFailed:
        return False
    return True


def status(core, _call: CommandCall) -> CommandResult:
    from config.build_info import APP_VERSION
    from winws_runtime.launch_control import launch_phase_from_state, mode_label_for_launch_method

    state = core.ui_state.snapshot()
    snapshot = core.runtime.snapshot()
    phase = launch_phase_from_state(state)
    method = core.launch_method()
    preset = _selected_preset(core, method)
    since = float(state.launch_running_since or 0.0)
    seconds = max(0, int(time.time() - since)) if phase == "running" and since else 0
    answers = _window_answers(core)
    searching = any(check.kind == running_checks.STRATEGY for check in running_checks.active())
    data = {
        "version": APP_VERSION,
        "phase": phase,
        "running": phase == "running",
        "mode": method,
        "preset": preset,
        "pid": snapshot.pid,
        "running_seconds": seconds,
        "last_error": str(state.launch_last_error or ""),
        "status_message": str(state.last_status_message or ""),
        "window_answers": answers,
        "strategy_search": searching,  # it switches the bypass off for its measurements
    }
    lines = [f"Zapret {APP_VERSION}: обход {PHASE_WORDS.get(phase, phase)}" + (f", {seconds} с" if seconds else "")]
    if searching:
        lines.append("Идёт подбор стратегии: обход на это время выключен (ход: check status)")
    lines.append(f"Режим: {mode_label_for_launch_method(method)}")
    if preset:
        lines.append(f"Пресет: {preset}")
    if snapshot.pid:
        lines.append(f"PID движка: {snapshot.pid}")
    if data["last_error"]:
        lines.append(f"Последняя ошибка: {data['last_error']}")
    if not answers:
        lines.append(f"Окно программы не отвечает дольше {WINDOW_ANSWER_TIMEOUT_S:.0f} с")
    return CommandResult("\n".join(lines), data)


def version(_core, _call: CommandCall) -> CommandResult:
    from config.build_info import APP_VERSION, CHANNEL

    return CommandResult(f"Zapret {APP_VERSION} ({CHANNEL})", {"version": APP_VERSION, "channel": CHANNEL})


def _tail(path: str, count: int) -> list[str]:
    with open(path, "rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - LOG_TAIL_BYTES))
        lines = stream.read().decode("utf-8", errors="replace").splitlines()
    return lines[-count:]


def log_tail(_core, call: CommandCall) -> CommandResult:
    from log.log import LOG_FILE

    count = LOG_LINES_DEFAULT
    if call.words:
        try:
            count = int(call.words[0])
        except ValueError:
            count = 0
        if len(call.words) > 1 or not 1 <= count <= LOG_LINES_MAX:
            raise CommandFailed(f"Сколько строк показать: число от 1 до {LOG_LINES_MAX}.")
    lines = _tail(LOG_FILE, count)
    return CommandResult("\n".join(lines), {"file": str(LOG_FILE), "lines": lines})


def winws_log(_core, call: CommandCall) -> CommandResult:
    """The journal of the engine sorted by connections: the page «Анализатор» and an agent read the same."""
    from winws_log_analyzer.parser import parse_winws_log_file

    if call.attachment is not None:
        path, progress, cancelled = call.attachment
        return CommandResult("", payload=parse_winws_log_file(path, progress_cb=progress, cancel_cb=cancelled))
    path = call.option("--from")
    if not path or not os.path.isfile(path):
        raise CommandFailed("log winws --from ФАЙЛ [часть имени сайта]: файл не найден.", code=EXIT_USAGE)
    result = parse_winws_log_file(path)
    wanted = call.text.casefold()
    rows = [
        {
            "site": item.hostname, "address": item.remote_ip, "port": item.remote_port, "protocol": item.proto, "kind": item.l7proto,
            "profiles": list(item.profile_names), "packets": item.packets_total, "verdicts": dict(item.verdict_counts), "applied": list(item.lua_applied),
        }
        for item in result.connections
        if not wanted or wanted in f"{item.hostname} {item.remote_ip}".casefold()
    ]
    rows.sort(key=lambda row: -row["packets"])
    lines = [f"Пакетов {result.packets_total}, соединений {len(result.connections)}, показано {min(len(rows), WINWS_ROWS)} из {len(rows)}"]
    lines += [f"{row['site'] or row['address']}:{row['port']} {row['protocol']}  пакетов {row['packets']}  {', '.join(row['profiles'])}" for row in rows[:WINWS_ROWS]]
    return CommandResult("\n".join(lines), {"file": path, "packets": result.packets_total, "connections": rows[:WINWS_ROWS], "found": len(rows)})


COMMANDS = (
    Command(("log", "winws"), "журнал движка по соединениям", winws_log, usage="[сайт]", takes_words=True, options=("--from",)),
    Command(("status",), "что сейчас с обходом: фаза, режим, пресет, ошибка", status),
    Command(("version",), "версия программы", version),
    Command(("log",), f"последние строки журнала (без числа: {LOG_LINES_DEFAULT})", log_tail, usage="[строк]", takes_words=True),
)
