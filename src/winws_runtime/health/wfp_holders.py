"""Кто держит фильтры WinDivert внутри Windows — фактами для журнала.

Новый движок закрывается с кодом 0x8032000A «на объект ссылаются другие объекты», и по отчётам 2026-12-22 это не проходит
само: 28 серий повторов с паузами до 4 с не помогли ни разу, у людей обход не запускался по 17-23 минуты. Ни кода, ни
состояния службы для причины мало: драйвер ставит в платформу фильтрации Windows (WFP) подслои, обработчики и фильтры, и
держать их может фильтр прежнего движка, другая копия драйвера или чужая программа. Здесь только чтение: список WFP
печатает сама Windows (``netsh wfp show state``, 0,2 с), сеансы отдаёт fwpuclnt.dll.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from collections import Counter
from utils.hidden_errors import hidden_error

_NAME = re.compile(r"<name>(WinDivert[^<]*)</name>")
_KINDS = (("Filter", "фильтров"), ("Callout", "обработчиков"), ("SubLayer", "подслоёв"))


def _state_text(timeout: int = 10) -> str:
    from utils.subproc import run_hidden

    handle, path = tempfile.mkstemp(prefix="zapret_wfp_", suffix=".xml")
    os.close(handle)
    try:
        run_hidden(["netsh", "wfp", "show", "state", f"file={path}"], wait=True, timeout=timeout)
        with open(path, encoding="utf-8", errors="replace") as stream:
            return stream.read()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def describe_state(text: str) -> str:
    """Сколько объектов WinDivert стоит в Windows и каких версий."""
    names = _NAME.findall(text or "")
    if not names:
        return "объектов WinDivert в Windows нет"
    counts = Counter()
    versions = set()
    for name in names:
        head, _, kind = name.partition("_")
        if head != "WinDivert":
            versions.add(head.removeprefix("WinDivert"))
        for prefix, word in _KINDS:
            if kind.startswith(prefix):
                counts[word] += 1
                break
        else:
            counts["прочих"] += not kind
    facts = [f"{word} {counts[word]}" for _prefix, word in _KINDS]
    if len(versions) > 1:
        facts.append("версии " + ", ".join(sorted(versions)))
    filters = Counter(name.partition("_")[2].removeprefix("Filter") for name in names if "_Filter" in name)
    if filters:
        facts.append("фильтры: " + ", ".join(f"{name}×{n}" if n > 1 else name for name, n in sorted(filters.items())[:8]))
    return "WinDivert в Windows: " + ", ".join(facts)


def _dynamic_sessions() -> list[tuple[int, bool, str]]:
    from platforms.windows.wfp_sessions import dynamic_sessions

    return dynamic_sessions()


def _process_name(pid: int) -> str:
    try:
        import psutil
    except ImportError:
        return "имя неизвестно"
    try:
        return psutil.Process(pid).name()
    except psutil.NoSuchProcess:
        return "процесса уже нет"
    except Exception:
        hidden_error()
        return "имя неизвестно"


def describe_sessions(sessions, process_name=_process_name) -> str:
    """Сеансы одной строкой: чей процесс и сколько их. Сеанс процесса, которого уже нет, — это и есть «держит мёртвый движок»."""
    counts = Counter((pid, kernel, name) for pid, kernel, name in sessions)
    if not counts:
        return "временных сеансов фильтрации нет"
    parts = []
    for (pid, kernel, name), n in sorted(counts.items()):
        text = f"{process_name(pid)} (PID {pid}{', драйвер' if kernel else ''}{', ' + name if name else ''})"
        parts.append(f"{text}×{n}" if n > 1 else text)
    return "временные сеансы фильтрации: " + ", ".join(parts[:15])


def wfp_holders_facts() -> str:
    """Обе половины одной строкой; отказ одной не мешает другой."""
    if sys.platform != "win32":
        return ""
    facts = []
    for describe, read in ((describe_state, _state_text), (describe_sessions, _dynamic_sessions)):
        try:
            facts.append(describe(read()))
        except Exception as exc:
            facts.append(f"{read.__name__.strip('_')}: не удалось узнать ({exc})")
    return "; ".join(facts)


__all__ = ["describe_sessions", "describe_state", "wfp_holders_facts"]
