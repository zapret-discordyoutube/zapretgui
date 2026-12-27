"""Три датчика вместо одного: пульс программы, вопрос окну и таймер. 27.12.2026 наблюдатель судил обо всём по себе."""

from __future__ import annotations

import time

import pytest

from log.pulse import Pulse
from ui import ui_freeze_watchdog as module


class _Pulse:
    """Пульс, который бьётся всегда, кроме названных промежутков."""

    def __init__(self, *silent) -> None:
        self._silent = silent

    def silence(self, since, until):
        inside = [min(until, to) - max(since, start) for start, to in self._silent if start < until and to > since]
        return max([0.5, *inside])

    def start(self) -> None: ...

    def stop(self) -> None: ...


@pytest.fixture
def build(monkeypatch):
    from PyQt6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    events: list[tuple] = []
    monkeypatch.setattr(module.pause_facts, "note_event",
                        lambda name, result, seconds, **fields: events.append((name, result, round(seconds, 1), fields)))
    made = []

    def _build(**kwargs):
        records: list[tuple[str, str]] = []
        watchdog = module.UiFreezeWatchdog(
            log_fn=lambda text, level: records.append((text, level)), stack_fn=lambda: "стек", busy_threads_fn=lambda: "",
            sample_fn=lambda: "", slept_fn=lambda: 0.0, native_timer=_NoDump(), **kwargs)
        made.append(watchdog)
        return watchdog, records, events

    yield _build
    for watchdog in made:
        watchdog.stop()


class _NoDump:
    def arm(self, seconds) -> None: ...

    def written(self) -> int:
        return 0

    def text_since(self, offset) -> str:
        return ""


def _walk(watchdog, steps) -> None:
    """(миг, ответило ли окно таймером к этому мигу)."""
    for moment, alive in steps:
        if alive:
            watchdog._last_beat = moment
        watchdog.tick(now=moment)


def test_the_pulse_tells_the_longest_silence():
    clock = iter([10.0, 10.5, 14.0, 14.5])
    pulse = Pulse(clock=lambda: next(clock))
    assert pulse.silence(1.0, 2.0) is None  # ещё не бился: сказать нечего
    for _ in range(4):
        pulse.beat()
    assert pulse.silence(10.2, 14.6) == 3.5
    assert pulse.silence(14.1, 15.0) == pytest.approx(0.5)
    assert pulse.silence(20.0, 27.0) == 7.0


def test_the_pulse_really_beats():
    pulse = Pulse(interval=0.02)
    started = time.monotonic()
    pulse.start()
    try:
        time.sleep(0.4)
        assert pulse.silence(started + 0.1, time.monotonic()) < 0.25
    finally:
        pulse.stop()


def test_a_short_stop_of_the_whole_program_is_not_the_windows_fault(build):
    # программа постояла 3 с, наблюдатель проснулся раньше окна: до 22.0.1.134 здесь было «Интерфейс не отвечал»
    watchdog, records, events = build(pulse=_Pulse((100.5, 103.5)), window_shown_fn=lambda: True)
    _walk(watchdog, [(100.0, True), (100.5, True), (103.5, False), (104.0, True), (104.5, True)])
    # 22.0.1.134: 1458 таких остановок у 285 человек, и ни причины, ни видно ли было окно
    assert [(level, "постояла 3.0 с" in text and "окно на экране" in text) for text, level in records] == [("INFO", True)]
    assert [event[:3] for event in events] == [("pause", "short", 3.0)]
    assert events[0][3]["window"] == "на экране" and events[0][3]["cause"]


def test_a_window_that_still_stands_after_the_stop_is_reported(build):
    watchdog, records, _events = build(pulse=_Pulse((100.5, 103.5)))
    _walk(watchdog, [(100.0, True), (100.5, True), *((103.5 + 0.5 * i, False) for i in range(5)), (106.0, True)])
    records = [record for record in records if "постояла" not in record[0]]
    assert "Интерфейс не отвечает 2.0с" in records[0][0]
    assert "Интерфейс не отвечал 3.0с" in records[-1][0]  # с последнего ответа прошло 5,5 с, 2,5 из них стояла вся программа


def test_the_watchdog_that_stuck_alone_does_not_blame_the_program(build):
    # 22.0.1.133: «вся программа стояла 11,4 с», а в журнале за это время девять строк других потоков
    watchdog, records, events = build(pulse=_Pulse())
    watchdog.tick(now=100.0)
    watchdog._last_beat = 111.9
    watchdog._slowest = ("таблица процессов", 11.0)
    watchdog.tick(now=112.0)
    assert [level for _text, level in records] == ["INFO"]
    assert "Сторож окна сам простоял 12.0 с (больше всего — таблица процессов, 11.0 с)" in records[0][0]
    assert "Вся программа стояла" not in records[0][0]
    assert events[0][:3] == ("watchdog", "late", 12.0)


def test_a_window_that_stood_while_the_watchdog_was_stuck_is_still_seen(build):
    watchdog, records, _events = build(pulse=_Pulse())
    watchdog._last_beat = 100.0
    watchdog.tick(now=100.0)
    watchdog.tick(now=112.0)
    assert any("Интерфейс не отвечает 12.0с" in text for text, _level in records)


def test_the_whole_program_that_stood_is_named_as_before(build):
    watchdog, records, events = build(pulse=_Pulse((100.0, 112.0)))
    watchdog._last_beat = 100.0
    watchdog.tick(now=100.0)
    watchdog.tick(now=112.0)
    assert "Вся программа стояла 12.0с" in records[0][0]
    assert events[0][3]["cause"]  # русские слова в итоге события база отбрасывает


def test_the_place_of_the_window_thread_is_named_when_everything_stood(build, monkeypatch):
    # 22.0.1.136: 11,5 с, поток окна стоял в загрузке шрифтов значков, а в журнале он прятался за «… и ещё потоков: 1»
    from core.background import ui_thread_guard

    monkeypatch.setattr(ui_thread_guard, "gui_thread_id", lambda: 0x3034)
    others = "".join(f'Thread 0x{n:08x} [bg-{n}] (most recent call first):\n  File "C:\\a\\b.py", line {n} in run\n' for n in range(1, 17))
    window = ('Thread 0x00003034 (most recent call first):\n  File "C:\\Z\\qtawesome\\iconic_font.py", line 410 in load_font\n'
              '  File "C:\\Z\\main\\entry.py", line 384 in main\n')
    watchdog, records, events = build(pulse=_Pulse((100.0, 112.0)))
    monkeypatch.setattr(watchdog, "_dump_since", lambda _offset: others + window)
    watchdog._last_beat = 100.0
    watchdog.tick(now=100.0)
    watchdog.tick(now=112.0)
    text = records[0][0]
    assert "Вся программа стояла 12.0с — iconic_font:load_font" in text
    assert text.splitlines()[2].startswith("  поток окна: qtawesome/iconic_font.py:410")
    assert events[0][3]["place"] == "iconic_font:load_font"


def _pump(seconds: float) -> None:
    from PyQt6.QtWidgets import QApplication

    until = time.monotonic() + seconds
    while time.monotonic() < until:
        QApplication.processEvents()
        time.sleep(0.005)


def test_a_living_window_with_late_timers_is_no_freeze(build):
    watchdog, records, events = build(pulse=_Pulse())
    watchdog._last_beat = time.monotonic() - 2.1  # таймер молчит, а очередь сообщений работает
    for _ in range(3):
        watchdog.check_once()
        _pump(0.05)
    watchdog.beat()
    watchdog.check_once()
    text, level = records[-1]
    assert level == "INFO" and module.TIMERS_LATE in text
    assert events[-1][3]["cause"] == module.TIMERS_LATE


def test_a_window_that_answers_only_at_the_end_was_frozen(build):
    watchdog, records, events = build(pulse=_Pulse())
    watchdog._last_beat = time.monotonic() - 2.1
    for _ in range(3):
        watchdog.check_once()
        time.sleep(module.QUICK_ANSWER_SECONDS / 2)  # очередь никто не разбирает: окно стоит
    _pump(0.05)
    watchdog.beat()
    watchdog.check_once()
    assert "WARNING" in records[-1][1]
    assert events[-1][3]["cause"] == "сама программа"


def test_the_place_seen_most_often_stands_in_the_first_words(build):
    # база отчётов хранит первые 300 знаков, хвост с замерами до неё не доходил
    watchdog, records, _events = build(pulse=_Pulse())
    watchdog._freeze_place = " — внутри Windows: работает"
    watchdog._samples = {"внутри Windows: работает": 1, "внутри Windows: explorer (ответ окна)": 5}
    watchdog._report_freeze_ended(3.0)
    assert "Интерфейс не отвечал 3.0с — внутри Windows: explorer (ответ окна)" in records[-1][0]
