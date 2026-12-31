from log.machine_pauses import MachinePauses


def _pauses(slept=0.0):
    state = {"now": 1000.0, "slept": slept}
    return MachinePauses(slept_fn=lambda: state["slept"], clock=lambda: state["now"]), state


def test_a_sleep_of_the_computer_is_not_a_late_engine():
    """Report d7bb55, 2026-12-30: «пакеты ждали движок 75935 мс», the computer slept for a minute."""
    pauses, state = _pauses()
    pauses.look()
    state.update(now=1076.0, slept=76.0)
    pauses.look()
    assert pauses.slept_during(75.9) == 76.0
    state["now"] += 12
    pauses.look()
    assert pauses.slept_during(59.2) == 76.0  # the copies are told 12 s later
    assert pauses.slept_during(0.3) == 0.0 and pauses.slept_during(200.0) == 0.0
    state["now"] += 60
    assert pauses.slept_during(75.9) == 0.0


def test_an_old_sleep_before_the_first_look_is_no_sleep_now():
    pauses, _state = _pauses(slept=5000.0)
    pauses.look()
    assert pauses.slept_during(10.0) == 0.0


def test_a_real_stop_after_a_night_of_sleep_is_not_hidden():
    pauses, state = _pauses()
    pauses.look()
    state.update(now=29800.0, slept=28800.0)  # the engine was off, the computer slept all night
    pauses.start()
    assert pauses.slept_during(28800.0) == 0.0
    state["slept"] += 28800.0  # the engine was on
    pauses.look()
    assert pauses.slept_during(20.0) == 0.0 and pauses.slept_during(28805.0) == 28800.0


def test_unknown_sleep_says_nothing():
    pauses, _state = _pauses(slept=None)
    pauses.look()
    pauses.look()
    assert pauses.slept_during(10.0) == 0.0


def test_the_program_and_the_engine_see_the_pause_of_each_other():
    """Report 58fc18, 2026-12-30: the engine 9 s, a second later the program 13.5 s."""
    pauses, state = _pauses()
    assert pauses.engine_near(13.5) == 0.0 and pauses.program_near(9.0) == 0.0
    pauses.engine_stood(9.0)
    state["now"] += 1
    pauses.engine_stood(0.3)
    assert pauses.engine_near(13.5) == 9.0
    pauses.program_stood(13.5)
    assert pauses.program_near(2.0) == 13.5
    state["now"] += 60
    assert pauses.engine_near(13.5) == 0.0 and pauses.program_near(2.0) == 0.0


def test_the_lines_of_the_log():
    from orchestra.native_events import format_event

    event = {"t": 0, "ev": "lag", "n": 1, "ms": 75935, "busy": 5, "before": 0, "orch": 0, "packets": 1, "fresh": 0, "own": 0, "cpu": 1}
    slept = format_event({**event, "slept_s": 76.0})
    assert "💤 COMPUTER SLEPT" in slept and "76 с" in slept and "ENGINE LATE" not in slept
    both = format_event({**event, "ms": 2357, "program_s": 3.5})
    assert "ENGINE LATE" in both and "в те же секунды стояла и сама программа (3,5 с)" in both
    copies = format_event({**event, "ms": 9035, "copy": 1, "program_s": 13.5})
    assert "стояла и сама программа (13,5 с)" in copies and "занят целиком" not in copies
    assert "сама программа" not in format_event(event)


def test_the_watchdog_names_the_engine_that_stood_too(monkeypatch):
    from log import machine_pauses
    from ui.ui_freeze_watchdog import _engine_words

    pauses, _state = _pauses()
    monkeypatch.setattr(machine_pauses, "PAUSES", pauses)
    assert _engine_words(13.5) == ""
    pauses.engine_stood(9.035)
    words = _engine_words(13.5)
    assert "движок обхода" in words and "9,0 с" in words and pauses.program_near(1.0) == 13.5
