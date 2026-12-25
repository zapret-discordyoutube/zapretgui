"""Падение прошлого запуска, о котором Python узнать не успел: доступ к чужой памяти, стек, системное завершение.

Обычное исключение уходит в автоотчёт сразу (log.crash_handler), а при нативном падении процесса уже нет: след остаётся
только в журнале faulthandler и в журнале событий Windows. ZAP-0488 2026-12-22: программа закрылась на «С обходом и без»
в BlockCheck, а в отчётах не было ни строки. При запуске ищется прошлый сеанс без отметки о конце, и о нём уходит отчёт.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

_TAIL = 256 * 1024
_STARTED = re.compile(r"^Session started: (\S+ \S+?)(?: \(PID (\d+)\))?$")
_ENDED = re.compile(r"^Session ended: .*\(PID (\d+)\)$")
_REPORTED = re.compile(r"^Session reported \(PID (\d+)\)$")
# «Windows fatal exception: code 0x8001010d» (занятый COM) faulthandler пишет почти в каждом исправном сеансе — такие
# коды начинаются с 8; смертельные — именованные (access violation, stack overflow) и 0xC…
_DEADLY = re.compile(r"^(Fatal Python error|Windows fatal exception: (?!code 0x(?![cC])))")
_TRACE_LINES = 60
_THREAD = re.compile(r"^(Current thread|Thread) (0x[0-9a-fA-F]+)( \[[^\]]*\])?")
# служебное начало каждого потока Python: места занимает много, а о причине не говорит
_THREAD_START = re.compile(r'File "[^"]*(?:[\\/]|")(?:threading\.py", line \d+ in (?:_bootstrap|_bootstrap_inner|run)|thread\.py", line \d+ in (?:_worker|run))$')
FOREIGN_THREAD = "Упал поток не из Python (Qt, Windows или драйвер): отметки «Current thread» в следе нет"


@dataclass
class Session:
    pid: int
    started: str
    ended: bool = False
    reported: bool = False
    lines: list[str] = field(default_factory=list)

    @property
    def trace(self) -> list[str]:
        """След падения: от последней настоящей аварии и дальше."""
        starts = [i for i, line in enumerate(self.lines) if _DEADLY.match(line)]
        return compact_trace(self.lines[starts[-1]:]) if starts else []


def compact_trace(lines: list[str]) -> list[str]:
    """Упавший поток первым и целиком, остальные короче: без служебного начала, одинаковые — одной записью со счётом.

    faulthandler пишет потоки от нового к старому, и упавший может стоять последним. 2026-12-22 в отчёт о падении вошли
    первые 40 строк — пять потоков, занятых DNS, — а упавшего среди них не было."""
    head: list[str] = []
    threads: list[tuple[str, list[str]]] = []
    for line in lines:
        if "C stack" in line:  # Python 3.14: на Windows там всегда «cannot get C stack»
            continue
        if _THREAD.match(line):
            threads.append((line, []))
        elif threads:
            threads[-1][1].append(line)
        else:
            head.append(line)
    if not threads:
        return head[:_TRACE_LINES]
    guilty = next((item for item in threads if item[0].startswith("Current thread")), None)
    result = head + ([guilty[0], *guilty[1]] if guilty else [FOREIGN_THREAD])
    groups: dict[tuple[str, ...], list[str]] = {}
    for item in threads:
        if item is not guilty:
            stack = tuple(line for line in item[1] if not _THREAD_START.search(line.rstrip())) or tuple(item[1][:1])
            groups.setdefault(stack, []).append(item[0])
    for stack, titles in groups.items():
        result += [titles[0] + (f" ×{len(titles)}" if len(titles) > 1 else ""), *stack]
    if len(result) > _TRACE_LINES:
        result = [*result[:_TRACE_LINES - 1], f"… след обрезан, всего потоков: {len(threads)}"]
    return result


def sessions(text: str) -> list[Session]:
    """Сеансы из журнала faulthandler с номером процесса (без номера — старая версия, о них судить нельзя)."""
    found: list[Session] = []
    for line in text.splitlines():
        line = line.rstrip()
        if match := _STARTED.match(line):
            found.append(Session(int(match[2] or 0), match[1]))
        elif match := (_ENDED.match(line) or _REPORTED.match(line)):
            ended = line.startswith("Session ended")
            for session in reversed(found):
                if session.pid == int(match[1]):
                    session.ended, session.reported = session.ended or ended, session.reported or not ended
                    break
        elif found and line and not line.startswith(("=====", "Python:", "Platform:")):
            found[-1].lines.append(line)
    return [session for session in found if session.pid]


def crashed(text: str, alive) -> Session | None:
    """Последний сеанс, который закрылся не сам: без отметки о конце, процесса уже нет, отчёта ещё не было.

    След faulthandler сам по себе не падение: Windows сообщает им и об ошибках, которые программа пережила."""
    for session in reversed(sessions(text)):
        if not session.ended and not session.reported and not alive(session):
            return session
    return None


def event_fields(xml: str) -> list[dict]:
    """Записи «Application Error» из wevtutil: модуль, код ошибки и смещение; порядок полей у Windows постоянный."""
    found = []
    for event in re.findall(r"<Event .*?</Event>", xml, re.S):
        data = [re.sub(r"<[^>]+>", "", item) for item in re.findall(r"<Data(?:\s[^>]*)?>.*?</Data>", event, re.S)]
        when = re.search(r"SystemTime=['\"]([^'\"]+)", event)
        if len(data) >= 9:
            try:
                pid = int(data[8], 16)
            except ValueError:
                pid = 0
            found.append({"app": data[0], "module": data[3], "code": data[6], "offset": data[7], "pid": pid,
                          "when": when[1] if when else ""})
    return found


def _windows_fault(pid: int) -> dict:
    if sys.platform != "win32":
        return {}
    query = "*[System[Provider[@Name='Application Error'] and (EventID=1000) and TimeCreated[timediff(@SystemTime) <= 172800000]]]"
    try:
        out = subprocess.run(["wevtutil", "qe", "Application", f"/q:{query}", "/rd:true", "/c:20", "/f:xml"],
                             capture_output=True, timeout=20, creationflags=0x08000000).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return {"missing": f"журнал Windows не прочитан: {type(exc).__name__}"}
    events = event_fields(out)
    missing = {"missing": f"в журнале Windows нет записи об этом падении (записей о других: {len(events)})"}
    return next((fault for fault in events if fault["pid"] == pid), missing)


def frames(summary: dict) -> list[str]:
    """Подпись падения для группировки: модуль и смещение, затем верхние функции программы из следа."""
    lines = list(summary.get("trace") or [])
    # только упавший поток: функции остальных случайны, по ним одно падение распалось бы на разные
    titles = [i for i, line in enumerate(lines) if _THREAD.match(line)]
    guilty = [] if FOREIGN_THREAD in lines else lines[:titles[1]] if len(titles) > 1 else lines
    calls = re.findall(r'File "([^"]+)", line \d+ in (\S+)', "\n".join(line for line in guilty if not _THREAD_START.search(line)))
    where = f"{summary.get('module', '')}+{summary.get('offset', '')}".strip("+")
    return ([where] if where else []) + ([] if calls or where else ["поток не из Python"]) + [f"{re.split(r'[\\/]', name)[-1]}:{func}" for name, func in calls[:8]]


def _alive(session: Session) -> bool:
    """Процесс этого сеанса ещё работает. Windows раздаёт номера заново: процесс моложе сеанса — уже другой."""
    try:
        import psutil

        if not psutil.pid_exists(session.pid):
            return False
        return psutil.Process(session.pid).create_time() <= datetime.fromisoformat(session.started).timestamp() + 5
    except Exception:
        return True  # не узнать — молчим, ложное падение хуже


def _program_started(session: Session) -> bool:
    try:
        return (datetime.now() - datetime.fromisoformat(session.started)).days < 7
    except ValueError:
        return False


def _dumped(pid: int) -> dict:
    """Снимок падения от Windows (platforms.windows.crash_dumps): он есть, только если процесс действительно упал."""
    if sys.platform != "win32":
        return {}
    from platforms.windows import crash_dumps

    return crash_dumps.take(crash_dumps.find(crash_dumps.program_name(), pid=pid))


def find(path: Path, *, alive=_alive, fault=_windows_fault, dumped=_dumped) -> dict | None:
    """Сводка для отчёта о падении прошлого запуска; найденный сеанс отмечается, второй раз о нём не сообщают.

    Без следа и без записи Windows процесс закрыли снаружи (диспетчер задач, выключение компьютера, обновление): это не
    падение, отчёта нет, остаётся только строка журнала."""
    from log.log import log

    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - _TAIL))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    session = crashed(text, alive)
    if session is None or not _program_started(session):
        return None
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"\nSession reported (PID {session.pid})\n")
    except OSError:
        return None
    found = dict(fault(session.pid))
    missing = found.pop("missing", "")
    dump = dumped(session.pid)
    if dump:
        found = {**found, **{key: dump[key] for key in ("code", "module", "offset")}}
        missing = ""
    if not found and not session.trace:
        log(f"Прошлый запуск (PID {session.pid}) закрыли снаружи: следов падения нет", "INFO")
        return None
    code, module = found.get("code", ""), found.get("module", "")
    # ошибку доступа внутри ctypes Python переживает, а след остаётся (проверено на win10): без записи Windows это не
    # доказанное падение, программу могли и закрыть
    from platforms.windows.strangers import text as strangers

    around = strangers()
    log(f"Прошлый запуск (PID {session.pid}, начат {session.started}) {'упал' if found else 'закрылся без отметки, возможно упал'}: "
        + (f"код {code} в {module}+{found.get('offset', '')}" if found else f"{session.trace[0]}; {missing}".rstrip("; "))
        + (f"\n  снимок Windows, модули в стеке упавшего потока: {' < '.join(dump['stack'])}" if dump else "")
        + (f"\n  {around}" if around else "")
        + "".join(f"\n  {line.strip()}" for line in session.trace[1:9]), "WARNING")
    return {"error": "native", "code": code, "module": module, "offset": found.get("offset", ""), "started": session.started,
            "event": missing, "trace": session.trace, "dump": bool(dump), "stack": dump.get("stack") or []}
