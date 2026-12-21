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
_TRACE_LINES = 40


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
        return self.lines[starts[-1]:][:_TRACE_LINES] if starts else []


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
    except (OSError, subprocess.SubprocessError):
        return {}
    return next((fault for fault in event_fields(out) if fault["pid"] == pid), {})


def frames(summary: dict) -> list[str]:
    """Подпись падения для группировки: модуль и смещение, затем верхние функции программы из следа."""
    calls = re.findall(r'File "([^"]+)", line \d+ in (\S+)', "\n".join(summary.get("trace") or []))
    where = f"{summary.get('module', '')}+{summary.get('offset', '')}".strip("+")
    return ([where] if where else []) + [f"{re.split(r'[\\/]', name)[-1]}:{func}" for name, func in calls[:8]]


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


def find(path: Path, *, alive=_alive, fault=_windows_fault) -> dict | None:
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
    found = fault(session.pid)
    if not found and not session.trace:
        log(f"Прошлый запуск (PID {session.pid}) закрыли снаружи: следов падения нет", "INFO")
        return None
    code, module = found.get("code", ""), found.get("module", "")
    log(f"Прошлый запуск (PID {session.pid}, начат {session.started}) упал: "
        + (f"код {code} в {module}" if found else session.trace[0]), "WARNING")
    return {"error": "native", "code": code, "module": module, "offset": found.get("offset", ""), "started": session.started,
            "trace": session.trace}
