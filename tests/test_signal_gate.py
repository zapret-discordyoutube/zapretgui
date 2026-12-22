"""Потоки проверки переживают «Стоп» и сам объект Qt: их поздние сообщения не доходят до него (автоотчёт 2026-12-22,
ZAP-A63C-5760-7A6D: BlockCheck остановили, тут же начали снова, программа упала на сигнале прошлой проверки)."""

from __future__ import annotations

import os
import threading
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip

from core.runtime.signal_gate import SignalGate


def test_closed_gate_sends_nothing_and_reports_the_first_late_call_once():
    sent, late = [], []
    gate = SignalGate(on_late=lambda: late.append(1))
    send = gate.wrap(sent.append)
    send("a")
    gate.close()
    send("b")
    send("c")
    assert sent == ["a"]
    assert late == [1]


def test_close_waits_for_a_send_that_has_begun():
    began, finish, done = threading.Event(), threading.Event(), []
    gate = SignalGate()

    def slow() -> None:
        began.set()
        finish.wait(5)
        done.append("sent")

    thread = threading.Thread(target=gate.wrap(slow))
    thread.start()
    began.wait(5)
    closer = threading.Thread(target=lambda: (gate.close(), done.append("closed")))
    closer.start()
    closer.join(0.1)
    assert closer.is_alive()
    finish.set()
    thread.join(5)
    closer.join(5)
    assert done == ["sent", "closed"]


def test_threads_left_by_a_stopped_blockcheck_do_not_touch_the_worker():
    from blockcheck.worker import BlockcheckWorker

    calls = {}

    def engine(scope, *, emit, progress, partial, **_kwargs):
        calls.update(emit=emit, progress=progress, partial=partial)
        progress("sites", 1, 2)
        return {"stopped": True}

    worker = BlockcheckWorker(report_path=lambda *_a: "", save_report=lambda *_a: "")
    seen = []
    worker.progress.connect(lambda *args: seen.append(args))
    worker.log_message.connect(seen.append)
    worker.partial.connect(seen.append)
    with patch("diagnostics.engine.run_blockcheck", engine):
        worker.run()
    assert seen == [("sites", 1, 2)]

    errors = []

    def late() -> None:
        try:
            for _ in range(50):
                calls["progress"]("sites", 2, 2)
                calls["emit"]("поздняя строка")
                calls["partial"]({"partial": True})
        except BaseException as error:  # noqa: BLE001 — любая ошибка здесь и есть провал
            errors.append(error)

    # объект ещё жив: сообщений после конца проверки всё равно нет
    late()
    assert seen == [("sites", 1, 2)]
    sip.delete(worker)
    threads = [threading.Thread(target=late) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert errors == []


def test_one_bad_event_does_not_stop_the_reading_of_the_rest():
    from orchestra.orchestra_runner import OrchestraRunner

    runner = OrchestraRunner.__new__(OrchestraRunner)
    taken, lines = [], []

    def handle(event) -> None:
        if event["ev"] == "addr_blocked":
            raise RuntimeError("can't start new thread")
        taken.append(event["ev"])

    runner._handle_event = handle
    with patch("orchestra.orchestra_runner.log", lambda text, level="INFO": lines.append((level, text))):
        for kind in ("success", "addr_blocked", "addr_blocked", "lock"):
            runner._take_event({"ev": kind})
    assert taken == ["success", "lock"]
    assert len(lines) == 1 and lines[0][0] == "ERROR" and "addr_blocked" in lines[0][1]
