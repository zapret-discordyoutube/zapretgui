"""Кого ждёт стоящее окно: слова в журнале вместо «внутри Qt или Windows» (21 человек одной строкой, 27.12.2026)."""

from __future__ import annotations

from platforms.windows import thread_wait
from ui import ui_freeze_watchdog as watchdog


def _node(kind: int, pid: int = 0):
    node = thread_wait._Node(kind=kind, status=3)
    if kind == thread_wait._THREAD_NODE:
        node.what.thread.pid = pid
    return node


def test_the_node_has_the_size_windows_expects():
    # WAITCHAIN_NODE_INFO: два DWORD и объединение на 272 байта; другой размер — чужие поля во всех звеньях после первого
    assert thread_wait.ctypes.sizeof(thread_wait._Node) == 280


def test_the_program_at_the_end_of_the_chain_is_named():
    names = {7: "explorer", 9: "avp"}.get
    chain = [_node(8, 1), _node(2), _node(8, 7)]
    assert thread_wait.waited_program(chain, 1, names) == "explorer (ответ окна)"
    # Проводник сам ждёт антивирус: держит тот, кто в конце
    assert thread_wait.waited_program([*chain, _node(4), _node(8, 9)], 1, names) == "avp (ответ окна)"
    assert thread_wait.waited_program([_node(8, 1), _node(1), _node(8, 1)], 1, names) == "другой поток программы (критическая секция)"
    assert thread_wait.waited_program([_node(8, 1)], 1, names) == ""
    assert thread_wait.waited_program([], 1, names) == ""


def test_the_words_carry_no_file_name_the_report_base_would_hide(monkeypatch):
    from platforms.windows import process_probe

    monkeypatch.setattr(process_probe, "iter_process_records_winapi", lambda: [(7, "Explorer.EXE")])
    assert thread_wait._program(7) == "Explorer"
    assert thread_wait._program(8) == "неизвестная программа"


def test_a_failure_of_one_question_keeps_the_answer_of_the_other(monkeypatch):
    monkeypatch.setattr(thread_wait, "_chain", lambda tid: 1 / 0)
    monkeypatch.setattr(thread_wait, "_call_number", lambda tid: 0x1007)
    monkeypatch.setattr(thread_wait, "call_name", lambda number: "NtUserMessageCall")
    assert thread_wait.waits_for(1) == "NtUserMessageCall"


def test_the_freeze_names_the_one_it_waits_for(monkeypatch):
    monkeypatch.setattr(watchdog, "thread_places", lambda ident, depth=0: [("C:/Zapret/main/entry.py", 384, "main")])
    monkeypatch.setattr(thread_wait, "waits_for", lambda ident: "explorer (ответ окна), NtUserMessageCall")
    assert watchdog._windows_place(1) == "внутри Windows, ждёт: explorer (ответ окна), NtUserMessageCall"
    assert watchdog._sample_gui_stack() == "внутри Windows, ждёт: explorer (ответ окна), NtUserMessageCall"
    monkeypatch.setattr(thread_wait, "waits_for", lambda ident: "")
    assert watchdog._windows_place(1) == "внутри Qt или Windows"
