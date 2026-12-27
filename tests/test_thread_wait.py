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


def _table(*processes) -> bytes:
    """Ответ Windows обо всех процессах: (номер, [(поток, состояние, причина)…])."""
    out = b""
    for index, (pid, threads) in enumerate(processes):
        raw = bytearray(256 + 80 * len(threads))
        raw[4:8] = len(threads).to_bytes(4, "little")
        raw[80:88] = pid.to_bytes(8, "little")
        for place, (tid, state, reason) in enumerate(threads):
            at = 256 + 80 * place
            raw[at + 48 : at + 56] = tid.to_bytes(8, "little")
            raw[at + 68 : at + 72] = state.to_bytes(4, "little")
            raw[at + 72 : at + 76] = reason.to_bytes(4, "little")
        if index < len(processes) - 1:
            raw[0:4] = len(raw).to_bytes(4, "little")
        out += bytes(raw)
    return out


def test_the_state_of_the_window_thread_is_found_among_all_processes():
    raw = _table((4, [(8, 5, 0)]), (77, [(100, 5, 13), (101, 1, 0)]), (90, [(100, 5, 17)]))
    assert thread_wait.state_in(raw, 77, 100) == (5, 13)
    assert thread_wait.state_in(raw, 77, 101) == (1, 0)
    assert thread_wait.state_in(raw, 77, 8) is None  # чужой поток с таким номером есть, нашего нет
    assert thread_wait.state_in(raw, 90, 100) == (5, 17)
    assert thread_wait.state_in(raw, 5, 1) is None
    assert thread_wait.state_words((5, 13)) == "ждёт сообщений"
    assert thread_wait.state_words((5, 28)) == "ждёт блокировку Windows"
    assert thread_wait.state_words((5, 25)) == "ждёт (причина 25)"
    assert thread_wait.state_words((1, 13)) == "ждёт процессора"


def test_a_thread_that_does_not_wait_gets_no_false_culprit(monkeypatch):
    # 22.0.1.133: «ждёт: NtUserKillTimer» — вызов давно кончился, поток стоял в очереди к процессору
    monkeypatch.setattr(thread_wait, "_state", lambda tid: (1, 0))
    monkeypatch.setattr(thread_wait, "_chain", lambda tid: 1 / 0)
    monkeypatch.setattr(thread_wait, "_call_number", lambda tid: 0x1007)
    monkeypatch.setattr(thread_wait, "call_name", lambda number: "NtUserKillTimer")
    assert thread_wait.waits_for(1) == "ждёт процессора"
    monkeypatch.setattr(thread_wait, "_state", lambda tid: (5, 28))
    assert thread_wait.waits_for(1) == "ждёт блокировку Windows, NtUserKillTimer"


def test_a_resting_window_differs_from_one_stuck_in_another_program(monkeypatch):
    # снято на win10: вызов в обоих случаях один и тот же, NtUserMsgWaitForMultipleObjectsEx
    monkeypatch.setattr(thread_wait, "_state", lambda tid: (5, 6))
    monkeypatch.setattr(thread_wait, "_call_number", lambda tid: 0x1007)
    monkeypatch.setattr(thread_wait, "call_name", lambda number: "NtUserMsgWaitForMultipleObjectsEx")
    monkeypatch.setattr("platforms.windows.process_probe.iter_process_records_winapi", lambda: [(7, "explorer.exe")])
    monkeypatch.setattr(thread_wait, "_chain", lambda tid: [_node(8, 1)])
    assert thread_wait.waits_for(1) == "ждёт сообщений"
    monkeypatch.setattr(thread_wait, "_chain", lambda tid: [_node(8, 1), _node(5), _node(8, 5), _node(9), _node(8, 7)])
    assert thread_wait.waits_for(1) == "ждёт события, explorer (ответ COM), NtUserMsgWaitForMultipleObjectsEx"


def test_a_failure_of_one_question_keeps_the_answer_of_the_other(monkeypatch):
    monkeypatch.setattr(thread_wait, "_state", lambda tid: 1 / 0)
    monkeypatch.setattr(thread_wait, "_chain", lambda tid: 1 / 0)
    monkeypatch.setattr(thread_wait, "_call_number", lambda tid: 0x1007)
    monkeypatch.setattr(thread_wait, "call_name", lambda number: "NtUserMessageCall")
    assert thread_wait.waits_for(1) == "NtUserMessageCall"


def test_the_freeze_names_the_one_it_waits_for(monkeypatch):
    monkeypatch.setattr(watchdog, "thread_places", lambda ident, depth=0: [("C:/Zapret/main/entry.py", 384, "main")])
    monkeypatch.setattr(thread_wait, "waits_for", lambda ident: "explorer (ответ окна), NtUserMessageCall")
    assert watchdog._windows_place(1) == "внутри Windows: explorer (ответ окна), NtUserMessageCall"
    assert watchdog._sample_gui_stack() == "внутри Windows: explorer (ответ окна), NtUserMessageCall"
    monkeypatch.setattr(thread_wait, "waits_for", lambda ident: "")
    assert watchdog._windows_place(1) == "внутри Qt или Windows"
