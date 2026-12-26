"""check run / find / apply / stop: what the provider blocks, and which strategy opens a site."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any

from blockcheck import running_checks
from cli.commands import launch
from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one

BUSY = "Проверка уже идёт. Остановить её: check stop."
SHOWN_STRATEGIES = 10
MODES = ("quick", "standard", "full")

_last_lock = threading.Lock()
_last_found: list[Any] = []  # strategies of the last search that opened the site: «check apply» takes them from here


@contextmanager
def _registered(kind: str, worker, call: CommandCall, target: str = ""):
    try:
        check = running_checks.begin(kind, worker, from_window=call.from_window, target=target)
    except running_checks.CheckBusy:
        raise CommandFailed(BUSY, data={"busy": True}) from None
    try:
        yield check
    finally:
        running_checks.end(check)


# ---- BlockCheck


def run(core, call: CommandCall) -> CommandResult:
    return _run_both(core, call) if call.has("--both") else _run_once(core, call)


def _run_both(core, call: CommandCall) -> CommandResult:
    """The button «С обходом и без»: a check as it is, a check in the opposite state, and Zapret goes back to what it was."""
    from blockcheck import paired_run

    def _switch(turn_on: bool):
        return core.in_window_thread(core.runtime.start if turn_on else core.runtime.stop)

    pair = paired_run.PairedRun(is_running=core.runtime.is_running, start=lambda: _switch(True), stop=lambda: _switch(False))
    pair.begin()
    first_label, second_label = pair.first_label, pair.second_label
    try:
        first = _run_once(core, call)
        trouble = pair.switch()
        if trouble:
            raise CommandFailed(f"Вторая проверка не началась: {trouble}.", data=first.data)
        until = time.monotonic() + paired_run.SETTLE_WAIT_SECONDS
        while not pair.settled():
            if time.monotonic() > until:
                raise CommandFailed("Вторая проверка не началась: Zapret не сменил состояние за 30 секунд.", data=first.data)
            time.sleep(0.2)
        time.sleep(paired_run.SETTLE_PAUSE_SECONDS)
        second = _run_once(core, call)
    finally:
        problem = pair.finish()
    text = f"=== {first_label} ===\n{first.text}\n\n=== {second_label} ===\n{second.text}" + (f"\n\n{problem}" if problem else "")
    return CommandResult(text, {"first": {"state": first_label, **first.data}, "second": {"state": second_label, **second.data}, "problem": problem})


def _run_once(core, call: CommandCall) -> CommandResult:
    from diagnostics.services import SCOPE_ALL, SCOPE_FULL

    worker = call.attachment
    if worker is None:
        worker = core.blockcheck.create_blockcheck_worker(
            scope=SCOPE_FULL if call.has("--full") else SCOPE_ALL, user_domains=list(call.words), ask_outside=call.has("--ask-outside"),
        )
    box: list = []
    worker.finished.connect(box.append)
    with _registered(running_checks.SITES, worker, call, call.text) as check:
        if not call.from_window:
            worker.progress.connect(lambda step, done, total: check.progress.update(step=str(step), done=int(done), total=int(total)))
        worker.run_check()
    report = box[0] if box else None
    if report is None:
        raise CommandFailed("Проверка остановлена.", data={"stopped": True})
    if report.get("failed"):
        raise CommandFailed(f"Проверка упала: {report.get('error')}")
    from utils.dataclass_json import to_plain

    text = "\n".join(str(line) for line in report.get("text") or ())
    return CommandResult(text, {} if call.from_window else {"report": to_plain(report)}, payload=report)


# ---- the search for a strategy


def _protocols() -> dict[str, str]:
    from blockcheck.strategy_search.probe_profile import PROTOCOL_STUN_VOICE, PROTOCOL_TCP_HTTPS, PROTOCOL_UDP_GAMES

    return {"site": PROTOCOL_TCP_HTTPS, "voice": PROTOCOL_STUN_VOICE, "games": PROTOCOL_UDP_GAMES}


def _one_of(call: CommandCall, option: str, values, default: str) -> str:
    value = call.option(option).lower() or default
    if value not in values:
        raise CommandFailed(f"{option} бывает: {', '.join(values)}.", code=EXIT_USAGE)
    return value


def _strategy_data(result) -> dict:
    return {
        "id": result.strategy_id,
        "name": result.strategy_name,
        "protocol": result.scan_protocol,
        "time_ms": round(float(result.time_ms or 0)),
        "lines": list(result.apply_lines),
    }


def _rows(results) -> list[dict]:
    return [
        {"name": item.strategy_name, "success": bool(item.success), "time_ms": item.time_ms, "protocol": item.scan_protocol}
        for item in results
    ]


def _best(results) -> list:
    """What the button «Применить лучшую» writes: the fastest for the site and, when found, the fastest for its QUIC."""
    from blockcheck.strategy_scan_page_plans import best_per_protocol

    return [results[index] for index in best_per_protocol(_rows(results))]


def _shown_name(item) -> str:
    """A site may get two strategies at once: for the usual HTTPS and for QUIC. Without the mark they look like a repeat."""
    from blockcheck.strategy_search.probe_profile import PROTOCOL_QUIC

    return f"{item.strategy_name} (QUIC)" if item.scan_protocol == PROTOCOL_QUIC else str(item.strategy_name)


def _found_text(found, target: str) -> str:
    lines = [f"Нашлось надёжных стратегий для {target}: {len(found)}."]
    ordered = sorted(found, key=lambda item: float(item.time_ms or 0) or 1e12)
    lines += [f"  {_shown_name(item)}: ответ за {float(item.time_ms or 0):.0f} мс" for item in ordered[:SHOWN_STRATEGIES]]
    if len(ordered) > SHOWN_STRATEGIES:
        lines.append(f"  … и ещё {len(ordered) - SHOWN_STRATEGIES}")
    return "\n".join(lines)


def _was_running(core) -> bool:
    return core.launch_control.phase() in {"starting", "running"}


def _start_again(core) -> str:
    """The search switches Zapret off for its measurements; whoever had it on gets it back."""
    try:
        core.in_window_thread(core.launch_control.phase)  # the stop made by the search reaches the state in the window thread
        return launch.start(core, CommandCall()).text
    except CommandFailed as exc:
        return f"Вернуть обход не удалось: {exc}"


def find(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:  # the button «Начать подбор»: the page listens to the worker itself
        with _registered(running_checks.STRATEGY, call.attachment, call):
            call.attachment.run_scan()
        return CommandResult("Подбор закончен.")

    protocols = _protocols()
    protocol = protocols[_one_of(call, "--protocol", tuple(protocols), "site")]
    plan = core.blockcheck.plan_scan_start(
        raw_target_input=call.text, scan_protocol=protocol, udp_games_scope="all",
        mode=_one_of(call, "--mode", MODES, "quick"), starting_status_text="",
    )
    if not call.words and protocol == protocols["site"]:
        raise CommandFailed("Назовите сайт: check find rutracker.org.", code=EXIT_USAGE)
    was_running = _was_running(core)
    worker = core.blockcheck.create_strategy_scan_worker(
        target=plan.target, mode=plan.mode, scan_protocol=plan.scan_protocol, udp_games_scope=plan.udp_games_scope,
        from_start=call.has("--from-start"), shutdown_sync=core.runtime.shutdown_sync_from_worker,
    )
    box: list = []
    worker.scan_finished.connect(box.append)
    worker.continue_question.connect(lambda _reason: worker.answer_continue(call.has("--even-if-open")))
    with _registered(running_checks.STRATEGY, worker, call, plan.target) as check:
        worker.phase_changed.connect(lambda text: check.progress.update(phase=str(text)))
        worker.strategy_started.connect(lambda name, index, total: check.progress.update(strategy=str(name), done=int(index), total=int(total)))
        worker.run_scan()
    report = box[0] if box else None
    if report is None:
        failure = CommandFailed("Подбор упал: причина в журнале (log).")
        return _finish(core, call, failure, start=was_running and not check.keep_runtime)
    return _finish(core, call, _search_result(core, call, report), start=was_running and not check.keep_runtime)


def _search_result(core, call: CommandCall, report) -> CommandResult | CommandFailed:
    from blockcheck.strategy_scan_page_plans import build_panel_outcome

    tried = [*report.working_strategies, *report.failed_strategies]
    outcome = build_panel_outcome(report, _rows(tried))
    # a site that opens without a bypass "works" with every strategy: there is nothing to write
    found = [] if report.baseline_accessible else [item for item in report.working_strategies if item.success and item.apply_lines]
    with _last_lock:
        _last_found[:] = found
    data = {
        "target": report.target,
        "outcome": outcome.kind,
        "tested": report.total_tested,
        "available": report.total_available,
        "seconds": round(report.elapsed_seconds, 1),
        "strategies": [_strategy_data(item) for item in found],
        "quic": report.quic_state,
        "hosts_suggestion": list(report.hosts_suggestion),
        "applied": [],
    }
    if found:
        text = _found_text(found, report.target)
        if call.has("--apply"):
            applied = [_write(core, item) for item in _best(found)]
            data["applied"] = [item.data for item in applied]
            text = "\n".join([text, *(item.text for item in applied)])
        else:
            text += "\nЗаписать лучшую в пресет: check apply. Другую: check apply <имя>."
        return CommandResult(text, data)
    text = f"{report.target}: {outcome.detail}"
    if len(report.hosts_suggestion) >= 2:
        address, host = report.hosts_suggestion[:2]
        text += f"\nУ сайта отвечает другой адрес. Записать его в hosts: hosts spare {host} --address {address}"
    return CommandResult(text, data) if outcome.kind == "open" else CommandFailed(text, data=data)


def _finish(core, _call: CommandCall, result: CommandResult | CommandFailed, *, start: bool) -> CommandResult:
    tail = _start_again(core) if start else ""
    if isinstance(result, CommandFailed):
        raise CommandFailed("\n".join(part for part in (str(result), tail) if part), code=result.code, data=result.data)
    return CommandResult("\n".join(part for part in (result.text, tail) if part), result.data)


# ---- «Применить»


def _write(core, item) -> CommandResult:
    from settings.mode import ZAPRET2_MODE

    result = core.blockcheck.apply_strategy(
        strategy_args=item.strategy_args, strategy_name=item.strategy_name, scan_target=item.target,
        scan_protocol=item.scan_protocol, apply_lines=tuple(item.apply_lines),
    )
    verb = "обновлён профиль" if result.operation == "updated" else "создан профиль"
    lines = [f"«{_shown_name(item)}» записана в пресет {result.selected_file_name}, {verb}: {result.applied_profile}."]
    lines += [str(warning) for warning in result.blob_warnings]
    right_mode = core.launch_method() == ZAPRET2_MODE
    if not right_mode:
        lines.append("Это пресет режима Zapret 2, а сейчас включён другой режим: стратегия заработает после mode set zapret2.")
    return CommandResult(
        "\n".join(lines),
        {
            "strategy": result.strategy_name, "protocol": item.scan_protocol, "preset": result.selected_file_name, "profile": result.applied_profile,
            "operation": result.operation, "works_in_current_mode": right_mode,
        },
        payload=result,
    )


def apply(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:  # the button «Применить»: the page hands over the row that was pressed
        result = core.blockcheck.apply_strategy(**call.attachment)
        return CommandResult("Стратегия записана в пресет.", payload=result)
    with _last_lock:
        found = list(_last_found)
    if not found:
        raise CommandFailed("Применять нечего: последний подбор не нашёл нужной стратегии, или его ещё не было. Найти: check find <сайт>. Сайту, который открывается и без обхода, стратегия не нужна.")
    chosen = [pick_one(call.text, found, names=lambda item: (item.strategy_name, item.strategy_id), what="Стратегия")] if call.words else _best(found)
    written = [_write(core, item) for item in chosen]
    return CommandResult("\n".join(item.text for item in written), {"applied": [item.data for item in written]})


def verify(core, call: CommandCall) -> CommandResult:
    """The site through the preset that works now: by the program itself, then by the browser of the person."""
    from blockcheck.strategy_apply_check import CHECK_BROWSER_UNKNOWN, CHECK_OK, apply_check_message

    host = call.text.strip().lower()
    if not host:
        raise CommandFailed("Назовите сайт: check verify rutracker.org.", code=EXIT_USAGE)
    worker = call.attachment
    if worker is None:
        if not core.runtime.is_running():
            raise CommandFailed("Обход не работает: проверять нечего. Включить: start.")
        worker = core.blockcheck.create_apply_check_worker(host, is_running=core.runtime.is_running, restarting=False)
    check = worker.run_check()
    said = apply_check_message(host, check)
    text = f"{said[1]}. {said[2]}" if said else f"Проверить не вышло: {check.text or 'проверку остановили'}."
    data = {"host": host, "result": check.code, "addresses": list(check.addresses), "browser": check.browser, "reason": check.text}
    # a browser that said nothing says nothing about the site either: the program itself has opened it
    if check.code not in (CHECK_OK, CHECK_BROWSER_UNKNOWN) and not call.from_window:
        raise CommandFailed(text, data=data)
    return CommandResult(text, data, payload=check)


# ---- both


def status(_core, _call: CommandCall) -> CommandResult:
    checks = running_checks.active()
    if not checks:
        return CommandResult("Проверка не идёт.", {"running": []})
    lines, data = [], []
    for check in checks:
        progress = dict(check.progress)
        name = "Подбор стратегии" if check.kind == running_checks.STRATEGY else "Проверка сайтов"
        phase = str(progress.get("phase") or "")
        # the words of the search name the step themselves: «[4/30] General ALT»
        steps = f"{progress['done']} из {progress['total']}" if progress.get("total") and not phase.startswith("[") else ""
        lines.append(", ".join(part for part in (f"{name} {check.target}".strip(), steps, phase) if part))
        data.append({"kind": check.kind, "target": check.target, "from_window": check.from_window, **progress})
    return CommandResult("\n".join(lines), {"running": data})


def engine(core, call: CommandCall) -> CommandResult:
    """Zapret on or off for the sake of a check. Unlike «start», it does not end the check that asks for it."""
    if call.text not in ("on", "off"):
        raise CommandFailed("check engine on или off.", code=EXIT_USAGE)
    turn_on = call.text == "on"
    if core.in_window_thread(core.runtime.start if turn_on else core.runtime.stop) is False:
        raise CommandFailed("Zapret не запустился." if turn_on else "Zapret не выключился.")
    return CommandResult("Zapret запускается." if turn_on else "Zapret останавливается.")


def stop(_core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:  # the button of a page stops its own check, also one that has not begun to measure yet
        call.attachment.stop()
        return CommandResult("Проверка останавливается.", {"stopped": 1})
    stopped = running_checks.stop_all()
    return CommandResult("Проверка останавливается." if stopped else "Проверка не идёт.", {"stopped": stopped})


def sites(core, call: CommandCall) -> CommandResult:
    """The own sites of a person on the tab «Проверка сайтов»."""
    if call.attachment is not None:
        action, domain = call.attachment
        return CommandResult("Готово.", payload=core.blockcheck.run_user_domain_action(action, domain))
    add, remove = call.option("--add"), call.option("--remove")
    if add:
        added = core.blockcheck.run_user_domain_action("add", add)
        if not added:
            raise CommandFailed(f"«{add}» не добавлен: это не адрес сайта или он уже в списке.")
        if not isinstance(added, str):
            raise CommandFailed(f"«{add}» не добавлен: это не видеосервер, проверять его незачем. Добавьте youtube.com.")
    if remove:
        core.blockcheck.run_user_domain_action("remove", remove)
    names = [str(name) for name in core.blockcheck.load_page_initial_state().user_domains]
    return CommandResult("\n".join(names) or "Своих сайтов в проверке нет.", {"sites": names})


PAST = {
    "sites": ("check_history", "проверка сайтов"), "domain": ("domain_history", "проверка сайта"),
    "dns": ("dns_history", "подмена DNS"), "servers": ("servers_history", "DNS-серверы"),
}


def past(core, call: CommandCall) -> CommandResult:
    """The past checks of the page, newest first; with a number, the whole report of one of them."""
    from diagnostics.history import history_rows

    kind, number = (*call.words, "", "")[:2] if call.words else ("sites", "")
    if kind not in PAST or len(call.words) > 2 or (number and not (number.isascii() and number.isdigit())):
        raise CommandFailed(f"check past {'|'.join(PAST)} [номер].", code=EXIT_USAGE)
    runs = list(reversed(getattr(core.blockcheck.load_page_initial_state(), PAST[kind][0])))
    if not number:
        rows = [{"number": index, "level": level, "check": title, "result": headline} for index, (level, title, headline) in enumerate(history_rows(reversed(runs)), 1)]
        return CommandResult("\n".join(f"{row['number']}. {row['check']}: {row['result']}" for row in rows) or "Прошлых проверок нет.", {"kind": kind, "checks": rows})
    if not 1 <= int(number) <= len(runs):
        raise CommandFailed(f"Есть проверки с 1 по {len(runs)}." if runs else "Прошлых проверок нет.")
    file = runs[int(number) - 1].get("log_file")
    text, report = _past_report(core, kind, file)
    if not text and not report:
        raise CommandFailed("Отчёт этой проверки уже удалён.")
    return CommandResult(text or "Отчёт в --json.", {"kind": kind, "report": report})


def _past_report(core, kind: str, file) -> tuple[str, Any]:
    from utils.dataclass_json import to_plain

    if kind == "sites":
        report = core.blockcheck.load_past_blockcheck_report(file) or {}
        sites = [f"{'открывается' if item.get('opens') else 'не открывается'}  {item.get('label') or item.get('key')}  {item.get('headline') or ''}".rstrip() for item in report.get("services") or ()]
        problems = [str(item.get("title") or item.get("text") or "") for item in report.get("problems") or ()]
        return "\n".join([*problems, *sites]), report
    if kind == "domain":
        return core.dns.load_past_domain_lookup(file), to_plain(core.dns.load_past_domain_lookup_report(file))
    if kind == "dns":
        return core.dns.load_past_dns_check_text(file), core.dns.load_past_dns_check_report(file)
    from dns.server_check_plans import build_text_report

    report = core.dns.load_past_server_check_report(file)
    return (build_text_report(report) if report is not None else ""), to_plain(report)


def note_video_fix(_core, call: CommandCall) -> CommandResult:
    """What was tried for the video of YouTube: the next check compares and says whether it helped."""
    from diagnostics import video_fix_journal

    action, target, report = call.attachment
    sweep = video_fix_journal.sweep_from_report(report)
    video_fix_journal.record(action, target, before=video_fix_journal.summary(sweep), network=video_fix_journal.network_key(sweep))
    return CommandResult("")


COMMANDS = (
    Command(("check", "note-video-fix"), "запись об исправлении видео", note_video_fix, hidden=True, window_only=True, changes=True),
    Command(("check", "run"), "BlockCheck: что блокирует провайдер, несколько минут (названные сайты добавятся к обычному набору; --both: с обходом и без него)", run, usage="[сайты]", takes_words=True,
            flags=("--full", "--ask-outside", "--both"), changes=True, long=True),
    Command(("check", "find"), "подобрать стратегию для сайта (минуты; обход на это время выключается)", find, usage="<сайт>",
            takes_words=True, flags=("--apply", "--from-start", "--even-if-open"), options=("--protocol", "--mode"), changes=True, long=True),
    Command(("check", "apply"), "записать найденную стратегию в пресет Zapret 2 (без имени: лучшую)", apply, usage="[стратегия]",
            takes_words=True, changes=True, writes=True),
    Command(("check", "verify"), "открыть сайт через работающий пресет: пробой программы и браузером", verify, usage="<сайт>",
            takes_words=True, changes=True, long=True),
    Command(("check", "status"), "идёт ли проверка и на каком она шаге", status),
    Command(("check", "stop"), "остановить проверку или подбор", stop, changes=True),
    Command(("check", "engine"), "переключить Zapret для проверки", engine, usage="on|off", takes_words=True, hidden=True, changes=True),
    Command(("check", "past"), "прошлые проверки и их отчёты: sites, domain, dns, servers", past, usage="[вид] [номер]", takes_words=True),
    Command(("check", "sites"), "свои сайты для проверки", sites, options=("--add", "--remove"), changes=True),
)
