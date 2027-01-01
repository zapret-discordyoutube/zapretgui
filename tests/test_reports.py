"""Автоотчёты (src/reports): маскирование, сбор в окна, очередь, отправка пачек, журналы, подсказки."""

from __future__ import annotations

import gzip
import json
import secrets
from pathlib import Path

import pytest

from reports import public
from reports.collector import Collector, subnet_of
from reports.identity import install_id, short_code
from reports.logs import LogUploads, compact
from reports.queue import DiskQueue
from reports.sanitize import clean
from reports.sender import NORMAL_PART, SMALL_PART, Answer, Sender


class Clock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_sanitize_hides_secrets_but_keeps_sites():
    text = (r"C:\Users\Иван Петров\AppData\Zapret\x.log token=abc123 password: 'p w' "
            "socks5://user:pass@1.2.3.4:1080 tg://proxy?server=a&secret=ee112233 youtube.com 142.250.1.7")
    out = clean(text)
    assert "Иван" not in out and r"C:\Users\<user>\AppData" in out
    assert "abc123" not in out and "p w" not in out and "user:pass" not in out and "ee112233" not in out
    assert "youtube.com" in out and "142.250.1.7" in out


def test_install_id_is_stable_and_code_matches_server_rule(tmp_path):
    first = install_id(tmp_path)
    assert first == install_id(tmp_path) and len(first) == 32
    assert short_code("3f9ac21b7e04" + "0" * 20) == "ZAP-3F9A-C21B-7E04"
    (tmp_path / "install-id").write_text("broken")
    assert install_id(tmp_path) != "broken"


def _event(ev="success", host="youtube.com", strategy="s1", ip="142.250.1.7", **extra):
    return {"ev": ev, "host": host, "strategy": strategy, "pool": "tls", "ip": ip, "ttfb": 120, **extra}


def test_collector_rolls_up_per_window_with_subnet():
    clock = Clock()
    col = Collector(clock=clock, offset=0)
    for _ in range(50):
        col.add_engine_event(_event())
    col.add_engine_event(_event(ev="fail", why="silent"))
    col.add_engine_event({"ev": "choose", "host": "x", "strategy": "s"})  # not a verdict
    assert col.take() == []  # window still open
    clock.now += 600
    rows = sorted(col.take(), key=lambda r: r["result"])
    assert [(r["result"], r["count"]) for r in rows] == [("fail", 1), ("ok", 50)]
    assert rows[1]["subnet"] == "142.250.1.0/24" and rows[1]["ms"] == 120 and rows[0]["why"] == "silent"
    assert subnet_of("[2a00:1370:8186:18d3::1]") == "2a00:1370:8186::/48"


def test_errors_go_out_at_once_and_are_grouped():
    col = Collector(clock=Clock(), offset=0)
    col.add_error("KeyError", "x", ["a.b:1"])
    col.add_error("KeyError", "y", ["a.b:1"])
    col.add_log_error("error", "Не удалось прочитать 12 байт из 5.6.7.8")
    col.add_log_error("error", "Не удалось прочитать 99 байт из 9.9.9.9")
    col.add_log_error("error", r"Обнаружен посторонний winws (PID 1: c:\users\<user>\desktop\zapret\bin\winws.exe)")
    col.add_log_error("error", r"Обнаружен посторонний winws (PID 2: c:\zapret\bin\winws.exe)")
    rows = col.take()
    assert sorted(r["count"] for r in rows) == [2, 2, 2]


def test_stuck_needs_five_failing_sites():
    clock = Clock()
    col = Collector(clock=clock, offset=0)
    for i in range(4):
        for _ in range(3):
            col.add_engine_event(_event(ev="fail", host=f"s{i}.com"))
    assert not col.stuck()
    for _ in range(3):
        col.add_engine_event(_event(ev="fail", host="s4.com"))
    assert col.stuck()
    col.add_engine_event(_event(ev="success", host="s4.com"))
    assert not col.stuck()


def test_a_failure_taken_back_is_not_another_failure():
    # users' logs 2026-12-22: every site answered 7-8 s late, each late answer was counted as one more failure
    col = Collector(clock=Clock(), offset=0)
    for i in range(6):
        for _ in range(3):
            col.add_engine_event(_event(ev="fail", host=f"s{i}.com"))
            col.add_engine_event(_event(ev="late", host=f"s{i}.com"))
    assert not col.stuck() and col.stuck_hosts() == []


def test_torrent_peers_without_a_name_do_not_mean_that_sites_do_not_open():
    col = Collector(clock=Clock(), offset=0)
    for i in range(8):
        for _ in range(4):
            col.add_engine_event(_event(ev="fail", host=f"83.94.{i}.0/24"))
    assert not col.stuck() and col.stuck_hosts() == []


def test_queue_round_trips_every_field_and_caps(tmp_path):
    clock = Clock()
    queue = DiskQueue(tmp_path / "q.jsonl", clock=clock)
    event = {"kind": "verdict", "t": 1, "host": "youtube.com", "subnet": "142.250.1.0/24", "proto": "tls", "strategy": "s1",
             "result": "fail", "count": 3, "why": "silent", "app": "chrome.exe", "ms": 120}
    queue.append([event, {"kind": "error", "type": "E", "message": "m", "frames": ["a:1"], "count": 1}])
    assert queue.peek(10)[0] == event  # every field survives the disk (Zapret KVN lost one for ten releases)
    queue.drop(1)
    assert len(queue) == 1
    clock.now += 8 * 86400
    queue.append([{"kind": "session"}])
    assert queue.peek(10) == [{"kind": "session"}]  # older than 7 days dropped


class FakeSender:
    def __init__(self, answers=None, limit=NORMAL_PART):
        self.answers = list(answers or [])
        self.posts: list[tuple[str, dict]] = []
        self.limit = limit

    def host(self):
        return "mirror.example"

    def part_limit(self, host):
        return self.limit

    def post(self, route, body):
        self.posts.append((route, json.loads(gzip.decompress(body))))
        return self.answers.pop(0) if self.answers else Answer(202, {})

    def get(self, route, headers):
        return 200, json.dumps({"schema": 1, "asn": 1, "targets": {}}).encode(), {"ETag": '"x"'}


def _service(tmp_path, sender, sources=None):
    return public.Service(tmp_path / "reports", sender=sender, clock=Clock(), sources=sources or (lambda: []))


def test_flush_sends_and_halves_a_refused_batch(tmp_path):
    sender = FakeSender([Answer(400, {}), Answer(202, {}), Answer(400, {}), Answer(202, {})])
    service = _service(tmp_path, sender)
    service.queue.append([{"kind": "session", "n": i} for i in range(4)])
    assert service.flush()
    sizes = [len(p[1]["events"]) for p in sender.posts]
    # 4 refused -> 2 sent -> 2 refused -> 1 sent -> 1 sent alone (the bad one went in a pair, then alone and accepted)
    assert sizes[:3] == [4, 2, 2] and len(service.queue) == 0
    assert all(p[1]["install_id"] == service.install_id for p in sender.posts)


def test_an_error_keeps_the_version_that_wrote_it_through_an_update(tmp_path):
    old = _service(tmp_path, FakeSender([]))
    old.app["version"] = "22.0.1.104"
    old.collector.add_log_error("WARNING", "driver is foreign")
    old.collector.add_feature("ui", "freeze", "", {"cause": "окно было скрыто"}, 2000)
    old.stop()  # the program is replaced: the rows wait in the queue on the disk
    sender = FakeSender([Answer(202, {})])
    new = _service(tmp_path, sender)
    new.app["version"] = "22.0.1.105"
    new.collector.add_log_error("WARNING", "driver is foreign")
    new.step()
    payload = sender.posts[0][1]
    assert payload["app"]["version"] == "22.0.1.105"
    assert [event["v"] for event in payload["events"] if event["kind"] == "warning"] == ["22.0.1.104", "22.0.1.105"]
    # a stall of the old window must not be counted for the new version (2026-12-29: 16 of 18 were)
    assert [event["v"] for event in payload["events"] if event["kind"] == "feature"] == ["22.0.1.104"]


def test_log_asked_by_the_server_goes_out_with_the_error_group(tmp_path):
    # 2026-12-21: most error groups had no log; the server now asks for one in its answer to the batch
    log = tmp_path / "zapret_log.txt"
    log.write_text("[18:00:00] [ERROR] Accept failed on a socket\n", encoding="utf-8")
    sig = "0123456789abcdef"
    sender = FakeSender([Answer(202, {"accepted": 1, "want_log": {"trigger": "error", "sig": sig}})])
    service = _service(tmp_path, sender, sources=lambda: [log])
    service.queue.append([{"kind": "error", "type": "log.error", "message": "Accept failed", "frames": ["x"]}])
    service.step()

    routes = [route for route, _body in sender.posts]
    assert routes[0] == "events" and "logs" in routes
    part = next(body for route, body in sender.posts if route == "logs")
    assert part["trigger"] == "error" and part["summary"] == {"sig": sig, "by": "server"}
    assert "Accept failed on a socket" in part["log"]


def test_crash_and_error_logs_carry_the_previous_run_too(tmp_path):
    # 2026-12-21: an error queued by the previous run came with only the new run's log
    old = tmp_path / "zapret_log_old.txt"
    old.write_text("[18:57:00] [ERROR] Наблюдатель обновления не подал признаков жизни\n", encoding="utf-8")
    new = tmp_path / "zapret_log_new.txt"
    new.write_text("[18:58:41] new run\n", encoding="utf-8")
    uploads = LogUploads(tmp_path / "uploads", clock=Clock(), sources=lambda: [new], previous=lambda: old)
    for trigger in ("error", "crash", "freeze"):
        record = json.loads(gzip.decompress(uploads.snapshot(trigger).read_bytes()))
        has_old = "не подал признаков жизни" in record["text"]
        assert has_old == (trigger != "freeze"), trigger  # a freeze is in this run
        assert "new run" in record["text"]


def test_feature_events_roll_up_per_window_with_their_fields():
    # owner 2026-12-21: presets, hosts, DNS report through one channel
    clock = Clock()
    collector = Collector(clock=clock, offset=0)
    for ms in (800, 1000, 1200):
        collector.add_feature("launch", "zapret2_mode", "ok", {"preset": "Default"}, ms)
    collector.add_feature("launch", "zapret2_mode", "fail", {"preset": "Default", "reason": "x"})
    assert collector.take() == []  # the window is still open
    clock.now += 600
    rows = sorted(collector.take(), key=lambda r: r["result"])
    assert rows[0] == {"kind": "feature", "t": rows[0]["t"], "area": "launch", "name": "zapret2_mode", "result": "fail",
                       "count": 1, "fields": {"preset": "Default", "reason": "x"}}
    assert rows[1]["count"] == 3 and rows[1]["ms"] == 1000 and rows[1]["fields"] == {"preset": "Default"}


def test_submit_feature_cleans_and_caps_fields(monkeypatch, tmp_path):
    service = _service(tmp_path, FakeSender())
    monkeypatch.setattr(public, "_service", service)
    public.submit_feature("dns", "zapret_dns", "fail", reason="token=SECRET " + "x" * 200, empty="", none=None)
    key = next(iter(service.collector._features))
    fields = dict(key[4])
    assert "SECRET" not in fields["reason"] and len(fields["reason"]) <= 80 and set(fields) == {"reason"}


def test_the_antivirus_is_told_once_a_run_by_everyone(monkeypatch, tmp_path):
    # 26.12.2026: 9 of 25 programs held from outside had Kaspersky, and nobody knew how many of all people have it
    service = _service(tmp_path, FakeSender())
    monkeypatch.setattr(public, "_service", service)
    monkeypatch.setattr("log.pause_facts.antivirus_name", lambda: "Kaspersky")
    monkeypatch.setattr(public, "TICK_S", 0)
    monkeypatch.setattr(service, "_previous_crash", lambda: None)
    steps = []

    def step():
        steps.append(len(service.collector._features))
        if len(steps) >= 4:
            service._stop.set()

    monkeypatch.setattr(service, "step", step)
    service._run()
    assert steps == [0, 1, 1, 1], "after the first step, not on the way of the start"
    key = next(iter(service.collector._features))
    assert key[1:3] == ("startup", "antivirus") and dict(key[4]) == {"antivirus": "Kaspersky"}


def test_a_malformed_log_request_is_ignored(tmp_path):
    sender = FakeSender([Answer(202, {"want_log": {"trigger": "error", "sig": "../../etc"}})])
    service = _service(tmp_path, sender, sources=lambda: [])
    service.queue.append([{"kind": "session"}])
    service.step()
    assert [route for route, _body in sender.posts] == ["events"]


def test_flush_stops_when_nobody_answers(tmp_path):
    service = _service(tmp_path, FakeSender([Answer(None, {})]))
    service.queue.append([{"kind": "session"}])
    assert not service.flush() and len(service.queue) == 1


def test_small_parts_keep_bodies_under_8k(tmp_path):
    sender = FakeSender(limit=SMALL_PART)
    service = _service(tmp_path, sender)
    service.queue.append([{"kind": "error", "type": "E", "message": secrets.token_hex(150), "frames": [str(i)], "count": 1}
                          for i in range(200)])
    assert service.flush()
    assert len(sender.posts) > 1 and len(service.queue) == 0
    assert all(len(gzip.compress(json.dumps(p[1]).encode())) <= SMALL_PART + 512 for p in sender.posts)


def test_sender_remembers_a_stalled_host(tmp_path):
    clock = Clock()
    sender = Sender(tmp_path / "s.json", host_fn=lambda: "m.example", post_fn=lambda url, body: Answer(None, {}), clock=clock)
    assert sender.part_limit("m.example") == NORMAL_PART
    sender.post("events", b"x" * (SMALL_PART + 1))
    assert sender.part_limit("m.example") == SMALL_PART


def test_compact_folds_repeats_ignoring_time():
    text = "[10:00:01] a\n[10:00:02] a\n[10:00:03] a\n[10:00:04] b"
    assert compact(text) == "[10:00:01] a ×3\n[10:00:04] b"


def test_a_named_moment_has_its_own_limit(tmp_path):
    # the refusal during a game takes the "engine" limit; the start after the game must still be reported
    log = tmp_path / "zapret_log.txt"
    log.write_text("[10:00:00] x\n", encoding="utf-8")
    uploads = LogUploads(tmp_path / "uploads", clock=Clock(), sources=lambda: [log])
    assert uploads.snapshot("engine", {"exit_code": 1}) and uploads.snapshot("engine") is None
    after = {"moment": "after_game", "phase": "running"}
    assert uploads.snapshot("engine", after) and uploads.snapshot("engine", after) is None


def test_log_snapshot_sends_in_parts_and_limits(tmp_path):
    log = tmp_path / "zapret_log.txt"
    log.write_text("".join(f"[10:00:{i % 60:02d}] line {i} token=SECRET\n" for i in range(30000)), encoding="utf-8")
    clock = Clock()
    uploads = LogUploads(tmp_path / "uploads", clock=clock, sources=lambda: [log])
    path = uploads.snapshot("crash", {"error": "KeyError"})
    assert path is not None and uploads.snapshot("crash") is None  # once per 6 h per trigger
    sender = FakeSender()
    assert uploads.send(path, install_id="a" * 32, app={}, sender=sender) == "done"
    parts = [p[1] for p in sender.posts]
    assert len(parts) > 1 and parts[-1]["final"] and [p["part"] for p in parts] == list(range(1, len(parts) + 1))
    joined = "".join(p["log"] for p in parts)
    assert "SECRET" not in joined and "line 29999" in joined and parts[0]["summary"]["error"] == "KeyError"
    assert not path.exists()


def test_a_crash_carries_the_version_of_the_run_that_crashed(tmp_path):
    old = tmp_path / "zapret_log_old.txt"
    old.write_text("[07:56:48] [🔹 main] === ЗАПУСК ПРИЛОЖЕНИЯ ===\n[07:56:48] [🔹 main] 22.0.1.60\n", encoding="utf-8")
    now = tmp_path / "zapret_log_now.txt"
    now.write_text("[08:00:00] x\n", encoding="utf-8")
    uploads = LogUploads(tmp_path / "uploads", clock=Clock(), sources=lambda: [now], previous=lambda: old)
    versions = {}
    for trigger in ("crash", "freeze"):
        sender = FakeSender()
        path = uploads.snapshot(trigger, {})
        uploads.send(path, install_id="a" * 32, app={"version": "new"}, sender=sender)
        versions[trigger] = sender.posts[0][1]["summary"].get("run_version")
    from config.build_info import APP_VERSION

    assert versions == {"crash": "22.0.1.60", "freeze": str(APP_VERSION)}


def test_engine_packet_trace_is_condensed_and_program_lines_stay():
    # 2026-12-21: packet trace was 74% of the log bytes and pushed the orchestrator events out of the snapshot
    from reports.logs import condense_engine_trace

    lines = ["[18:00:00] → TRY: youtube.com [TLS] strategy=s1"]
    for i in range(1000):
        lines += [f"packet: id={i} len=1500 inbound", f"dpi desync src=1.2.3.4:{i} dst=5.6.7.8:443", "fixing tcp checksum"]
        if i == 500:
            lines += ["[18:00:05] ✓ SUCCESS: youtube.com strategy=s1", "Traceback (most recent call last):", "  File x"]
    lines += ["[18:00:09] ✗ FAIL: rutracker.org"]
    out = condense_engine_trace("\n".join(lines), keep=50).split("\n")
    assert len(out) < 80
    for kept in ("[18:00:00] → TRY", "[18:00:05] ✓ SUCCESS", "Traceback", "  File x", "[18:00:09] ✗ FAIL"):
        assert any(line.startswith(kept) for line in out), kept
    assert out[-2].startswith("fixing tcp checksum")  # the newest trace lines stay as they are
    summaries = [line for line in out if line.startswith("[трассировка пакетов движка")]
    assert len(summaries) == 2 and "packet" in summaries[0]


def test_snapshot_condenses_the_engine_log_only(tmp_path):
    engine = tmp_path / "orchestra_20261221_180000.log"
    engine.write_text("[18:00:00] → TRY: x\n" + "packet: id=1 len=1\n" * 3000, encoding="utf-8")
    program = tmp_path / "zapret_log_2026.txt"
    program.write_text("plain line\n" * 3000, encoding="utf-8")
    uploads = LogUploads(tmp_path / "uploads", clock=Clock(), sources=lambda: [program, engine], previous=lambda: None)
    record = json.loads(gzip.decompress(uploads.snapshot("engine").read_bytes()))
    assert "трассировка пакетов движка" in record["text"] and "→ TRY: x" in record["text"]
    assert "plain line ×3000" in record["text"]  # the program's own log: only the usual folding of repeats


def test_a_log_without_trace_is_not_touched():
    from reports.logs import condense_engine_trace

    text = "[18:00:00] [INFO] a\n[18:00:01] → TRY: x\nTraceback (most recent call last):\n  File y"
    assert condense_engine_trace(text, keep=0) == text


def test_log_send_resumes_after_network_loss(tmp_path):
    log = tmp_path / "zapret_log.txt"
    log.write_text("x\n" * 200000, encoding="utf-8")
    uploads = LogUploads(tmp_path / "uploads", clock=Clock(), sources=lambda: [log])
    log.write_text("".join(f"{i}\n" for i in range(200000)), encoding="utf-8")
    path = uploads.snapshot("button")
    sender = FakeSender([Answer(202, {}), Answer(None, {})])
    assert uploads.send(path, install_id="a" * 32, app={}, sender=sender) == "later"
    sender2 = FakeSender()
    assert uploads.send(path, install_id="a" * 32, app={}, sender=sender2) == "done"
    assert sender2.posts[0][1]["part"] == 2


def test_service_step_collects_sends_and_fetches_hints(tmp_path, monkeypatch):
    from reports import hints

    target = tmp_path / "hints.json"
    monkeypatch.setattr(hints, "hints_path", lambda: target)
    sender = FakeSender()
    service = _service(tmp_path, sender)
    service.collector.add_error("E", "m", ["a:1"])
    service.step()
    assert sender.posts and sender.posts[0][0] == "events"
    assert json.loads(target.read_text())["schema"] == 1


def test_the_journal_says_why_a_silent_connection_was_closed():
    from orchestra.native_events import hang_text

    text = hang_text({"ev": "hung", "in": 0, "wait": 2100, "whole": 1})
    assert "2,1 с молчит на первый запрос" in text and "следующую" in text
    assert "замер на" in hang_text({"ev": "hung", "in": 19000, "wait": 4200, "whole": 0})


def test_hints_become_engine_lines(tmp_path):
    from reports.hints import engine_hints_path, engine_lines, write_engine_file

    data = {"schema": 1, "targets": {"youtube.com|tls": ["s1", "s2"], "rutracker.org#6|tls": ["s3"], "bad|": ["x"]},
            "subnets": {"142.250.1.0/24|quic": ["q1"], "2a00:1370:8186::/48|unknown": ["u1", "bad,id"]},
            "nets": {"57.128.0.0/16": 16276, "9.9.0.0/16": 1}, "hosters": {"16276|tls": ["h1", "h2"]},
            "protos": {"tls": ["s1"]}}
    assert sorted(engine_lines(data)) == sorted([
        "N\ttls\t57.128.0.0/16\th1,h2",
        "T\ttls\tyoutube.com\ts1,s2", "T\ttls\trutracker.org#6\ts3", "S\tquic\t142.250.1.0/24\tq1",
        "S\tunknown\t2a00:1370:8186::/48\tu1", "P\ttls\t-\ts1"])
    path = Path(engine_hints_path(str(tmp_path)))
    write_engine_file(data, path)
    assert path.name == "hints.tsv" and path.read_text().count("\n") == 6


def test_public_functions_do_nothing_until_started(monkeypatch):
    monkeypatch.setattr(public, "_service", None)
    public.submit_engine_event(_event())
    public.submit_log_issue("error", "x")
    public.request_log_upload("crash")
    public.submit_scan("x", "tcp", "found")


def test_settings_default_on(monkeypatch):
    from settings.schema import default_program

    assert default_program()["reports_enabled"] is True



def test_freeze_frames_group_across_install_folders():
    from reports.collector import frames_of_text

    a = 'File "C:\\Zapret\\Dev\\_INTER~1\\main\\entry.py", line 372, in main\n  File "C:\\Zapret\\Dev\\_INTER~1\\ui\\window_presence.py", line 125, in _run_in_thread\n  File "C:\\Zapret\\Dev\\_INTER~1\\threading.py", line 1011, in start'
    b = 'File "D:\\ссс\\Zapret\\Dev\\_internal\\main\\entry.py", line 372, in main\n  File "D:\\ссс\\Zapret\\Dev\\_internal\\ui\\window_presence.py", line 125, in _run_in_thread\n  File "<frozen importlib._bootstrap>", line 1, in x'
    assert frames_of_text(a) == frames_of_text(b) == ["main/entry.main:372", "ui/window_presence._run_in_thread:125"]


def test_stuck_summary_names_the_sites():
    clock = Clock()
    col = Collector(clock=clock, offset=0)
    for i in range(5):
        for _ in range(3 + i):
            col.add_engine_event(_event(ev="fail", host=f"s{i}.com"))
    assert col.stuck() and col.stuck_hosts()[0] == "s4.com" and len(col.stuck_hosts()) == 5


def test_log_request_summary_is_sanitized(tmp_path):
    service = _service(tmp_path, FakeSender())
    service.request_log("engine", {"output": [r"C:\Users\Ivan\Zapret token=abc"]})
    assert service._log_requests[0][1]["output"] == [r"C:\Users\<user>\Zapret token=<hidden>"]


def test_log_error_with_a_traceback_keeps_the_exception_line():
    # 2026-12-21: «Exception in callback _ProactorBasePipeTransport._call_connection_lost()» 431 times, cause unknown
    from reports.collector import Collector

    col = Collector(clock=lambda: 1000.0, offset=0)
    text = (
        "Exception in callback _ProactorBasePipeTransport._call_connection_lost()\n"
        "Traceback (most recent call last):\n"
        '  File "C:\\Zapret\\Dev\\_internal\\asyncio\\events.py", line 84, in _run\n'
        "ConnectionAbortedError: [WinError 10053] connection aborted\n"
    )
    col.add_log_error("error", text)
    rows = [r for r in col.take(force=True) if r.get("type") == "log.error"]
    assert len(rows) == 1
    assert rows[0]["message"].endswith("ConnectionAbortedError: [WinError 10053] connection aborted")
    assert rows[0]["frames"][-1] == "ConnectionAbortedError: [WinError #] connection aborted"


def test_an_old_orchestrator_log_is_not_sent(tmp_path, monkeypatch):
    # reports of 2026-12-24: every second orchestrator log in them was days or months old
    import os
    from types import SimpleNamespace

    import config.runtime_layout as layout
    from reports.logs import default_sources

    log = tmp_path / "orchestra_20261224_180000.log"
    log.write_text("[18:00:00] → TRY: x\n", encoding="utf-8")
    monkeypatch.setattr(layout, "APPLICATION_PATHS", SimpleNamespace(logs_dir=tmp_path))
    assert log in default_sources()
    old = log.stat().st_mtime - 2 * 86400
    os.utime(log, (old, old))
    assert log not in default_sources()


def test_a_name_that_takes_no_reports_gives_way_to_another(tmp_path, monkeypatch):
    """29.12.2026: 98 попыток подряд под одним именем, и в журнале ни слова о причине."""
    from reports.sender import SILENT_FOR_S, SMALL_PART, Answer, Sender
    from utils import site_links

    said, now = [], [1000.0]

    class Names:
        def hosts(self):
            return ["a.example", "b.example"]

        def note_failure(self, host, exc):
            said.append(f"{host}: {exc}")

    monkeypatch.setattr(site_links, "mirror_list", lambda family="git": Names())
    monkeypatch.setattr(site_links, "chosen_host", lambda family="git": "a.example")
    asked = []

    def post(url, body):
        asked.append(url.split("/")[2])
        return Answer(None, {}, error="ReadTimeout") if "a.example" in url else Answer(202, {})

    sender = Sender(tmp_path / "s.json", post_fn=post, clock=lambda: now[0])
    sender.post("events", b"x" * (SMALL_PART + 1))  # a big part: the same name gets a small one first
    sender.post("events", b"x")
    sender.post("events", b"x")
    assert asked == ["a.example", "a.example", "b.example"]
    assert "ReadTimeout" in said[0]
    now[0] += SILENT_FOR_S + 1
    assert sender.host() == "a.example"
