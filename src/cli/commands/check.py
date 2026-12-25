"""check run / stop: BlockCheck, what the provider blocks and how."""

from __future__ import annotations

import threading

from cli.model import Command, CommandCall, CommandFailed, CommandResult

_lock = threading.Lock()
_running: list = []


def run(core, call: CommandCall) -> CommandResult:
    from diagnostics.services import SCOPE_ALL, SCOPE_FULL

    worker = call.attachment
    if worker is None:
        worker = core.blockcheck.create_blockcheck_worker(
            scope=SCOPE_FULL if call.has("--full") else SCOPE_ALL, user_domains=list(call.words), ask_outside=call.has("--ask-outside"),
        )
    with _lock:
        if _running:
            raise CommandFailed("Проверка уже идёт. Остановить её: check stop.")
        _running.append(worker)
    box: list = []
    worker.finished.connect(box.append)
    try:
        worker.run_check()
    finally:
        with _lock:
            _running.remove(worker)
    report = box[0] if box else None
    if report is None:
        raise CommandFailed("Проверка остановлена.", data={"stopped": True})
    if report.get("failed"):
        raise CommandFailed(f"Проверка упала: {report.get('error')}")
    from utils.dataclass_json import to_plain

    text = "\n".join(str(line) for line in report.get("text") or ())
    return CommandResult(text, {} if call.from_window else {"report": to_plain(report)}, payload=report)


def stop(_core, _call: CommandCall) -> CommandResult:
    with _lock:
        workers = list(_running)
    for worker in workers:
        worker.stop()
    return CommandResult("Проверка останавливается." if workers else "Проверка не идёт.", {"stopped": len(workers)})


COMMANDS = (
    Command(("check", "run"), "BlockCheck: что блокирует провайдер (это несколько минут)", run, usage="[сайты]", takes_words=True,
            flags=("--full", "--ask-outside"), changes=True),
    Command(("check", "stop"), "остановить BlockCheck", stop, changes=True),
)
