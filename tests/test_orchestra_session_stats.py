"""Числа главной страницы оркестратора: только сайты с именем, понятные итоги."""

from __future__ import annotations

from collections import Counter

import pytest

from orchestra.block_picture import summary_lines
from orchestra.orchestra_runner import OrchestraRunner
from orchestra.session_stats import BAR_S, HOUR_BARS, SessionStats


@pytest.fixture(scope="session")
def qapp():
    """Живёт до конца прогона: с закрытием приложения пропали бы общие объекты qfluentwidgets и упали бы соседние тесты."""
    from PyQt6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


class Run:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0
        self.stats = SessionStats(clock=lambda: self.now)

    def add(self, host, ev="success", *, times=1, pool="tls", **more):
        for _ in range(times):
            self.stats.add({"ev": ev, "host": host, "pool": pool, "strategy": "multisplit_1", **more})


def test_only_named_sites_are_counted_and_a_hundred_is_a_real_hundred() -> None:
    run = Run()
    assert run.stats.view().percent == 0
    run.add("172.1.1.0/24", times=500, pool="stun")
    run.add("5.5.5.0/24", times=9)
    run.add("chatgpt.com#6", times=999, ttfb=168, app="codex.exe")
    assert run.stats.view().percent == 100 and run.stats.view().opened == 999
    run.add("ovh.net", "fail", why="retrans")
    view = run.stats.view()
    assert view.percent == 99 and view.failed == 1 and view.sites == 1 and view.answer_ms == 168
    assert view.favourites[0].host == "chatgpt.com" and view.favourites[0].app == "codex"


def test_the_last_hour_is_thirty_bars_and_the_old_ones_go() -> None:
    run = Run()
    run.add("a.com", times=3)
    for _ in range(HOUR_BARS * 3):
        run.now += BAR_S
        run.add("b.com", "fail", why="rst")
    bars = run.stats.view().bars
    assert len(bars) == HOUR_BARS and {bar.failed for bar in bars} == {1} and {bar.opened for bar in bars} == {0}
    assert len(run.stats._bars) <= HOUR_BARS * 2 and bars[-1].start <= run.now


def test_troubled_sites_are_those_that_fail_now() -> None:
    run = Run()
    run.add("once.com", "fail", why="retrans")
    run.add("dead.com", "fail", times=3, why="retrans")
    run.add("flaky.com", times=5)
    run.add("flaky.com", "fail", times=4, why="cut")
    run.add("cured.com", "fail", times=4, why="cut")
    run.add("cured.com")
    view = run.stats.view()
    assert [(site.host, site.count, site.why) for site in view.troubled] == [
        ("dead.com", 3, "запрос не доходит (по имени)"), ("flaky.com", 4, "обрыв по объёму")]
    run.add("dead.com", "late", times=2)  # сервер всё же ответил
    assert [site.host for site in run.stats.view().troubled] == ["flaky.com"]
    run.now += 1000
    assert not run.stats.view().troubled


def test_sites_without_a_bypass_are_told_apart() -> None:
    run = Run()
    run.add("vk.ru", times=5, strategy="pass")
    run.add("x.com", times=2)
    view = run.stats.view()
    assert (view.sites, view.bypassed) == (2, 1) and [site.bypass for site in view.favourites] == [False, True]


def test_the_tiles_speak_in_words() -> None:
    from orchestra.ui.session_view import duration_text, tiles_of

    run = Run()
    empty = tiles_of(run.stats.view(), known=5, locked=2, provider="")
    assert empty["share"] == ("—", "откройте любой сайт", "") and empty["provider"][0] == "—"
    run.add("a.com", times=19, ttfb=63)
    run.add("b.com", "fail", why="rst")
    run.now += 4200
    tiles = tiles_of(run.stats.view(), known=2114, locked=756, provider="good")
    assert tiles["share"] == ("95 %", "удач 19, неудач 1 за 1 ч 10 мин", "good")
    assert tiles["answer"] == ("63 мс", "это быстро", "good") and tiles["sites"][:2] == ("2114", "со своей стратегией: 756")
    assert tiles_of(run.stats.view(), known=1, locked=0, provider="bad")["provider"] == ("Сбой", "сайты без обхода молчат", "bad")
    assert [duration_text(value) for value in (5, 120, 7260, 90000)] == ["меньше минуты", "2 мин", "2 ч 1 мин", "1 д 1 ч"]


def test_the_chart_and_the_lists_tell_the_same_in_words(qapp) -> None:
    from orchestra.ui.session_view import SessionPanel

    run = Run()
    run.add("a.com", times=7, ttfb=40)
    run.add("dead.com", "fail", times=3, why="cut")
    panel = SessionPanel()
    panel.resize(1100, 200)
    panel.show()
    panel.show_view(run.stats.view())
    qapp.processEvents()
    assert not panel.grab().isNull()
    assert "открылось: 7\nне открылось: 3" in panel.chart.bar_text(HOUR_BARS - 1)
    assert panel.chart.accessibleDescription() == "За час открылось 7, не открылось 3"
    assert panel.bad.note(panel.bad._rows[0]) == "обрывают ответ" and "Неудач подряд: 3. Обрыв по объёму" in panel.bad.row_text(panel.bad._rows[0])
    assert not panel.best_card.isHidden()
    panel.resize(600, 200)
    qapp.processEvents()
    assert panel.best_card.isHidden() and not panel.bad_card.isHidden()
    panel.close()


def test_repeats_are_named_in_the_picture_and_nameless_ones_are_written_once() -> None:
    """Владелец 2026-12-26: «почему в логах иногда не попадают сайты?»; 420 из 1125 строк были о Tailscale."""
    runner = OrchestraRunner.__new__(OrchestraRunner)
    relay = {"ev": "success", "pool": "stun", "host": "157.180.28.0/24", "strategy": "s1", "app": "tailscaled.exe"}
    site = {"ev": "success", "pool": "tls", "host": "chatgpt.com#6", "strategy": "s1", "app": "codex.exe"}
    assert not runner._repeat_success(relay, now=0.0) and runner._repeat_success(relay, now=5000.0)
    assert not runner._repeat_success(site, now=0.0)
    assert runner._repeat_success(site, now=60.0) and runner._repeat_success(site, now=70.0)
    runner._forget_success(relay)
    assert not runner._repeat_success(relay, now=5001.0)  # после неудачи — снова новость
    assert runner._quiet_successes == Counter({"chatgpt.com#6": 2})
    lines = summary_lines([{**site, "t": 10}], quiet=runner._quiet_successes)
    assert lines[1].endswith("открылись как раньше, отдельной строки нет: chatgpt.com (IPv6) ×2")
