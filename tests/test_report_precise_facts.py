"""What a report lacked on 2026-12-22 (ZAP-0488: «5000 мс» in Discord, 33 strategies on a video server): the order of
events inside the ten-minute window, the ping of a call, how much came, and what the person changed by hand."""

from reports.collector import Collector


def _rows(events):
    now = [1000.0]
    col = Collector(clock=lambda: now[0], window_s=600, offset=0)
    for at, event in events:
        now[0] = at
        col.add_engine_event(event)
    return col.take(force=True)


def test_a_dead_call_shows_its_ping_and_its_moment():
    base = {"pool": "discord", "host": "104.29.137.0/24", "strategy": "s", "ip": "104.29.137.5"}
    rows = _rows([
        (1210, {**base, "ev": "success", "ttfb": 73, "ping": 73, "pings": 1, "pongs": 1}),
        (1300, {**base, "ev": "fail", "why": "voice_lost", "ping": 5000, "pings": 9, "pongs": 4, "in": 52000}),
        (1420, {**base, "ev": "fail", "why": "voice_lost", "ping": 80, "pings": 5, "pongs": 4, "in": 9000}),
    ])
    ok, fail = rows
    assert (ok["at"], ok["ping"], "last" in ok, "lost" in ok) == (10, 73, False, False)
    assert (fail["at"], fail["last"], fail["ping"], fail["lost"], fail["kb"], fail["count"]) == (100, 220, 5000, 5, 50, 2)


def test_odd_values_do_not_break_the_row():
    row, = _rows([(1201, {"ev": "fail", "pool": "tls", "host": "a.com", "strategy": "s", "why": "retrans", "wait": "x", "resent": 3, "in": None, "ping": -1})])
    assert row["sent"] == 3 and not {"wait", "kb", "ping", "lost"} & set(row)


def test_the_persons_actions_are_reported_without_the_site(monkeypatch):
    from orchestra import control

    seen = []
    monkeypatch.setattr("reports.public.submit_feature", lambda *args, **fields: seen.append((args, fields)))

    class Runner:
        def apply_user_change(self, change):
            return False

    service = control.OrchestraService(Runner())
    service.clear_learned()
    service.ban("example.com", "tls", "s1")
    assert seen == [(("orchestra", "action", "reset"), {}), (("orchestra", "action", "ban"), {})]
