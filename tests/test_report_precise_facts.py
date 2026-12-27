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


def test_a_request_the_server_held_is_visible():
    # ZAP-0488 2026-12-22: a live stream «замер» with a strategy of 58 successes; the server answered seconds later
    from orchestra.native_events import details_text

    base = {"pool": "tls", "host": "googlevideo.com", "strategy": "s", "ip": "188.254.91.173", "port": 443, "req": 3}
    ok = {**base, "ev": "success", "why": "dialogue", "wait": -1, "held": 9300}
    lost = {**base, "ev": "fail", "why": "stalled", "wait": 4100, "ask_resent": 3}
    kept = {**lost, "wait": 20100, "ask_resent": 0}
    assert "ответа ждали 9,3 с" in details_text(ok)
    assert "запрос не доходил, повторов 3" in details_text(lost)
    assert "запрос до сервера дошёл" in details_text(kept)
    assert "дош" not in details_text({k: v for k, v in kept.items() if k != "ask_resent"})  # an older engine
    rows = _rows([(1201, ok), (1202, lost)])
    assert rows[0]["held"] == 9300 and rows[1]["again"] == 3


def test_what_the_server_said_when_it_was_asked():
    # owner 2026-12-25: «ты уверен, что это сайт, а не ТСПУ?» - a late answer alone proves neither
    from orchestra.native_events import block_kind, details_text, format_event, late_text, unjudged_text

    base = {"t": 0, "pool": "tls", "host": "discord.com", "strategy": "s", "ip": "162.159.138.232", "port": 443, "req": 1, "asked": 2}
    late = {**base, "ev": "late", "dur": 7100}
    held, lost, unheard = dict(late, said="held"), dict(late, said="lost", missing=1448), dict(late, said="unheard", missing=700)
    assert "медлил сам сайт" in late_text(held) and "дороге" not in late_text(held)
    assert "терялся по дороге" in late_text(lost) and "терялся по дороге" in late_text(unheard)
    for unknown in (dict(late, said=""), {k: v for k, v in late.items() if k != "asked"}):  # nothing seen, an older engine
        assert "не видно" in late_text(unknown) and "медленный сервер" not in late_text(unknown) and "сам сайт" not in late_text(unknown)
    assert format_event(lost).count("по дороге") == 1  # said once in a line
    fail = {**base, "ev": "fail", "why": "stalled", "wait": 4100, "ask_resent": 0}
    assert "не дошёл (не хватает 1 КБ)" in details_text(dict(fail, said="lost", missing=1448))
    assert "не хватает 517 Б" in details_text(dict(fail, said="lost", missing=517))
    assert "ответа не видно" in details_text(dict(fail, said="")) and "запрос до сервера дошёл" in details_text(dict(fail, said=""))
    assert "не блокировка" in block_kind(dict(fail, said="held")) and "ТСПУ" in block_kind(dict(fail, said="lost"))
    assert "ещё не отвечал" in unjudged_text({"why": "server_slow", "n": 1})
    assert "Медлит сам сайт" in unjudged_text({"why": "server_held", "n": 1})
    ok = {**base, "ev": "success", "why": "complete", "held": 9300, "said": "held"}
    assert "ответа ждали 9,3 с · сервер подтвердил" in details_text(ok)
    rows = _rows([(1201, ok), (1202, ok), (1203, dict(fail, said="lost")), (1204, dict(fail, said=""))])
    assert rows[0]["said_held"] == 2 and (rows[1]["said_lost"], rows[1]["said_none"]) == (1, 1)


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


def test_why_a_dead_video_server_was_waited_for_longer():
    # reports 27.12.2026: half of the dead video servers cost 21 s, and the line did not say why
    from orchestra.native_events import details_text

    base = {"pool": "tls", "host": "googlevideo.com", "strategy": "s", "ip": "74.125.110.7", "port": 443, "ev": "fail", "why": "stalled", "req": 1, "wait": 9100}
    alone, left = {**base, "asked": 3, "said": "", "alone": 1}, {**base, "wait": 20400, "unasked": "left"}
    assert "других соединений в это время не было" in details_text(alone) and "закрыла свою сторону" in details_text(left)
    row, = _rows([(1201, alone), (1202, alone), (1203, left)])
    assert (row["alone"], row["unasked_left"], row["said_none"]) == (2, 1, 2)
