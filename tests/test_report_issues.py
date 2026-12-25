"""Каждая ошибка и каждое предупреждение — в базу отчётов сразу, с местом и строками вокруг (владелец 2026-12-25)."""

from __future__ import annotations

import pytest

from reports import public
from reports.collector import Collector
from reports.issues import IssueBook, context_of, pattern_of, place_of_caller, severity
from test_reports import Clock, FakeSender


def test_levels_of_the_journal_with_and_without_signs():
    assert [severity(x) for x in ("⚠ WARNING", "WARNING", "🔁❌ ERROR", "❌ ERROR", "CRITICAL", "INFO", "🔄 RELEASE", "⏱ UI", "DEBUG")] == [
        "warning", "warning", "error", "error", "critical", "", "", "", ""]


@pytest.mark.parametrize("a, b", [
    ("Служба Monkey указывает на чужой драйвер WinDivert: C:\\Zapret\\Dev\\exe\\Monkey64.sys",
     "Служба Monkey указывает на чужой драйвер WinDivert: D:\\Мои программы (x86)\\Zapret\\Monkey64.sys"),
    ("Вся программа стояла 9.6с, вместе с фоновыми потоками: остановка короткая, снимка потоков нет (программа заняла процессор на 0.2 с)",
     "Вся программа стояла 17с, вместе с фоновыми потоками: остановка короткая, снимка потоков нет (программа заняла процессор на 14 с, диск)"),
    ("Не найдены обязательные итоговые списки: other.txt, ipset-all.txt; выполняем полную подготовку",
     "Не найдены обязательные итоговые списки: other.txt, ipset-all.txt, ipset-ru.txt; выполняем полную подготовку"),
    ("Значок «fa5b.adobe» не нарисован: Invalid icon name \"adobe\"", "Значок «mdi.x» не нарисован: Invalid icon name \"x\""),
    ("посредники не записаны: 159.194.200.33, 193.233.112.88", "посредники не записаны: 1.2.3.4"),
])
def test_the_same_trouble_of_different_people_is_one_kind(a, b):
    assert pattern_of(a) == pattern_of(b) and len(pattern_of(a)) > 15


def test_different_troubles_stay_apart():
    said = {pattern_of(x) for x in ("Вся программа стояла 5с: диск был занят записью", "Вся программа стояла 5с: процессор был занят другими программами",
                                    "UiMetric: scope=page name=SERVERS stage=constructor elapsed=212ms", "UiMetric: scope=page name=ORCHESTRA stage=constructor elapsed=212ms")}
    assert len(said) == 4


def test_the_first_one_goes_at_once_and_repeats_every_ten_minutes():
    clock = Clock()
    book = IssueBook(clock=clock)
    assert book.add("warning", "log.warning", "a", ["m.f", "a"]) is True
    assert book.add("warning", "log.warning", "a", ["m.f", "a"]) is False
    (row,) = book.take()
    assert row["count"] == 2 and row["fresh"]
    assert book.add("warning", "log.warning", "a", ["m.f", "a"]) is False
    clock.now += 60
    assert book.take() == [] and book.pending()
    clock.now += 600
    (row,) = book.take()
    assert row["count"] == 1 and "fresh" not in row
    book.add("warning", "log.warning", "a", ["m.f", "a"])
    assert len(book.take(force=True)) == 1  # выход из программы


def test_a_broken_loop_with_a_new_text_each_time_is_cut():
    book = IssueBook(clock=Clock())
    assert sum(book.add("error", "E", "m", [str(i)]) for i in range(1000)) == 300


def test_lines_around_without_time_marks_and_secrets():
    journal = "\n".join([f"[10:00:0{i}] [INFO] шаг {i}" for i in range(9)] + ["[10:00:09] [⏱ UI] ⏱ UiMetric: x", "[10:00:09] [WARNING] беда случилась",
                                                                       "[10:00:10] [INFO] token=abc123 дальше", ""])
    lines = context_of("беда случилась\nхвост", journal)
    assert lines[0].endswith("шаг 0") and "беда случилась" in lines[-2] and "abc123" not in lines[-1] and not any("⏱" in x for x in lines)
    assert context_of("другого не было", journal) == []


@pytest.fixture()
def service(tmp_path, monkeypatch):
    svc = public.Service(tmp_path, sender=FakeSender(), clock=Clock(), sources=lambda: [])
    monkeypatch.setattr(public, "_service", svc)
    monkeypatch.setattr("reports.hints.refresh", lambda sender: "same")
    return svc


def test_a_warning_reaches_the_server_with_its_place_and_context(service):
    from log.log import log

    log("перед бедой", "INFO")
    log("Проба: адрес 1.2.3.4 не записан", "⚠ WARNING")
    log("Проба: адрес 5.6.7.8 не записан", "⚠ WARNING")
    log("после беды", "INFO")
    assert service._soon
    service.step()
    (event,) = [e for route, body in service.sender.posts if route == "events" for e in body["events"] if e["kind"] == "warning"]
    assert event["type"] == "log.warning" and event["count"] == 2 and "fresh" not in event
    assert event["frames"][0].endswith("test_a_warning_reaches_the_server_with_its_place_and_context") and event["frames"][1] == "Проба: адрес # не записан"
    assert any("перед бедой" in x for x in event["around"]) and any("после беды" in x for x in event["around"])


def test_a_logged_exception_is_no_longer_lost(service):
    from log.log import log_exception

    try:
        raise ValueError("плохое число 7")
    except ValueError as error:
        log_exception(error, "проба")
    (row,) = service.collector.take()
    assert row["kind"] == "error" and "ValueError: плохое число 7" in row["message"] and row["frames"][-1] == "ValueError: плохое число #"


def test_plain_lines_are_not_sent(service):
    from log.log import log

    log("обычная строка", "INFO")
    log("⏱ 5ms", "⏱ UI")
    assert service.collector.take() == [] and not service._soon


def test_complaints_of_the_engine_itself(service):
    from orchestra.orchestra_runner import _ENGINE_COMPLAINT, _report_engine_line

    for line in ("LUA ERROR: fake: 'blob' arg required", "windivert: error opening filter: The object is referenced", "windivert: reinject of packet id=5 failed"):
        assert _ENGINE_COMPLAINT.match(line)
    for line in ("desync ERROR. passing packet unmodified.", 'orchestra: {"ev":"fail","why":"error"}', "Loaded 8 hosts from x.txt"):
        assert not _ENGINE_COMPLAINT.match(line)
    _report_engine_line("windivert: reinject of packet id=5 failed")
    (row,) = service.collector.take()
    assert row["type"] == "engine.error" and row["frames"] == ["winws2", "windivert: reinject of packet id=# failed"]


def test_place_is_the_module_that_wrote_the_line():
    assert place_of_caller().endswith("test_report_issues.test_place_is_the_module_that_wrote_the_line")
    assert Collector(clock=Clock(), offset=0).add_log_error("error", "x", "a.b") is True
