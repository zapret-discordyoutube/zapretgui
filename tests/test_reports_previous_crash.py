"""Падение прошлого запуска попадает в автоотчёт (ZAP-0488 2026-12-22: BlockCheck закрыл программу, в отчётах — ничего)."""

from __future__ import annotations

from datetime import datetime

from reports.previous_crash import FOREIGN_THREAD, crashed, event_fields, find, frames, sessions

NOW = datetime.now()
HEAD = "\n" + "=" * 60 + "\nSession started: {0} (PID {1})\nPython: 3.14\nPlatform: Windows 10\n" + "=" * 60 + "\n\n"
TRACE = ('Windows fatal exception: access violation\n\nCurrent thread 0x1 (most recent call first):\n'
         '  File "C:\\Zapret\\Dev\\blockcheck\\ui\\page.py", line 10 in _on_done\n  File "a.py", line 2 in run\n'
         "\nCurrent thread's C stack trace (most recent call first):\n  <cannot get C stack on this system>\n")


def _log(tmp_path, *parts):
    path = tmp_path / "faulthandler.log"
    path.write_text("".join(parts), encoding="utf-8")
    return path


def test_a_session_without_an_end_and_with_a_trace_is_reported_once(tmp_path):
    path = _log(tmp_path, HEAD.format(NOW, 11), "Session ended: x (PID 11)\n", HEAD.format(NOW, 12), TRACE, HEAD.format(NOW, 13))
    seen = dict(alive=lambda session: session.pid == 13, fault=lambda pid: {})
    summary = find(path, **seen)
    assert summary["error"] == "native" and "access violation" in summary["trace"][0]
    assert frames(summary) == ["page.py:_on_done", "a.py:run"]
    assert not any("C stack" in line for line in summary["trace"])
    assert find(path, **seen) is None


def test_an_error_the_program_survived_is_not_a_crash(tmp_path):
    path = _log(tmp_path, HEAD.format(NOW, 12), TRACE, "Session ended: x (PID 12)\n")
    assert find(path, alive=lambda session: False, fault=lambda pid: {}) is None


def test_a_process_closed_from_outside_is_not_a_crash(tmp_path):
    # the busy COM message is in almost every healthy session on win10
    for lines in ("", TRACE.replace("access violation", "code 0x8001010d")):
        path = _log(tmp_path, HEAD.format(NOW, 12), lines)
        assert find(path, alive=lambda session: False, fault=lambda pid: {}) is None
    path = _log(tmp_path, HEAD.format(NOW, 12), TRACE.replace("access violation", "code 0xc0000374"))
    assert find(path, alive=lambda session: False, fault=lambda pid: {})["trace"]


def test_the_windows_event_names_the_module_when_python_left_no_trace(tmp_path):
    path = _log(tmp_path, HEAD.format(NOW, 12))
    fault = {"module": "Qt6Core.dll", "code": "c0000409", "offset": "1a2b", "pid": 12}
    summary = find(path, alive=lambda session: False, fault=lambda pid: fault)
    assert (summary["code"], summary["module"]) == ("c0000409", "Qt6Core.dll")
    assert frames(summary) == ["Qt6Core.dll+1a2b"]


def _many_threads(first: str) -> str:
    start = '  File "C:\\Z\\concurrent\\futures\\thread.py", line 86 in run\n  File "C:\\Z\\threading.py", line 1024 in run\n'
    dns = "".join(f'Thread 0x{number:x} [Pool_{number}] (most recent call first):\n'
                  f'  File "C:\\Z\\utils\\dns_wire.py", line 537 in _connect_tls\n{start}' for number in range(16, 46))
    return f"Windows fatal exception: access violation\n\n{dns}{first}"


def test_the_crashed_thread_is_named_even_when_it_is_the_last_of_thirty(tmp_path):
    # 2026-12-22: the report kept 40 lines, five DNS threads; the crashed one was cut off
    path = _log(tmp_path, HEAD.format(NOW, 12), _many_threads(
        'Current thread 0x2 [guard] (most recent call first):\n  File "C:\\Z\\dns\\guard.py", line 7 in _loop\n'))
    summary = find(path, alive=lambda session: False, fault=lambda pid: {"missing": "записи нет"})
    assert summary["trace"][1].startswith("Current thread 0x2 [guard]")
    assert frames(summary) == ["guard.py:_loop"] and summary["event"] == "записи нет"
    assert len(summary["trace"]) == 5 and "×30" in summary["trace"][3]


def test_a_crash_outside_python_is_not_blamed_on_a_random_thread(tmp_path):
    path = _log(tmp_path, HEAD.format(NOW, 12), _many_threads(""))
    summary = find(path, alive=lambda session: False, fault=lambda pid: {})
    assert summary["trace"][1] == FOREIGN_THREAD and frames(summary) == ["поток не из Python"]


def test_sessions_of_older_versions_are_not_judged():
    old = HEAD.format(NOW, 1).replace(" (PID 1)", "")
    assert sessions(old) == [] and crashed(old, lambda session: False) is None


def test_application_error_event_is_parsed():
    data = ["Zapret.exe", "22.0", "aa", "Qt6Core.dll", "6.8", "bb", "c0000005", "0001", "0x1f4c", "01dc", "C:\\x"]
    xml = "<Event xmlns='u'><System><TimeCreated SystemTime='2026-12-22T00:00:00Z'/></System><EventData>" + "".join(
        f"<Data Name='n'>{item}</Data>" for item in data) + "</EventData></Event>"
    assert event_fields(xml)[0] == {"app": "Zapret.exe", "module": "Qt6Core.dll", "code": "c0000005", "offset": "0001",
                                    "pid": 0x1F4C, "when": "2026-12-22T00:00:00Z"}
