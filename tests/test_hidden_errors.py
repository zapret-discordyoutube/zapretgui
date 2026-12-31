"""Errors the program steps over are counted by one module for the whole program (owner 2026-12-31)."""

from __future__ import annotations

import re

import pytest

from utils import hidden_errors
from utils.hidden_errors import hidden_error


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(hidden_errors, "_rows", {})
    monkeypatch.setattr(hidden_errors, "_listener", None)


def _stumble(error: BaseException) -> None:
    try:
        raise error
    except Exception:
        hidden_error()


def test_the_place_the_kind_and_the_number_are_known():
    for _ in range(3):
        _stumble(PermissionError(13, "нет прав"))
    _stumble(ValueError("x"))
    assert hidden_errors.take() == [
        (f"{__name__}._stumble", "PermissionError 13", "[Errno 13] нет прав", 3), (f"{__name__}._stumble", "ValueError", "x", 1)]
    _stumble(ValueError("y"))
    assert hidden_errors.take() == [], "повторы не шлются каждые полминуты"
    assert hidden_errors.take(everything=True) == [(f"{__name__}._stumble", "ValueError", "x", 1)]


def test_a_widget_that_is_gone_is_no_error_and_no_error_is_no_row():
    _stumble(RuntimeError("wrapped C/C++ object of type QLabel has been deleted"))
    hidden_error()
    assert hidden_errors.take() == []


def test_the_memory_has_an_end(monkeypatch):
    monkeypatch.setattr(hidden_errors, "MAX_KINDS", 2)
    for number in range(5):
        _stumble(OSError(number + 1, "x"))
    assert len(hidden_errors.take()) == 2


def test_the_journal_tells_the_first_case_and_counts_what_is_said_quietly(monkeypatch):
    from log.log import global_logger, log

    lines: list[str] = []
    monkeypatch.setattr(global_logger._store, "publish", lambda text: lines.append(text) or 0)
    monkeypatch.setattr(global_logger, "verbose_logging", False)
    _stumble(ValueError("до журнала"))
    hidden_errors.listen(global_logger.tell_hidden_error)
    for _ in range(2):
        try:
            raise KeyError("имя")
        except KeyError as exc:
            log(f"не нашлось: {exc}", "DEBUG")
    assert [line.split("] ", 2)[2].strip() for line in lines] == [
        f"· обойдённая ошибка, {__name__}._stumble: ValueError: до журнала",
        f"· обойдённая ошибка, {__name__}.test_the_journal_tells_the_first_case_and_counts_what_is_said_quietly: KeyError: 'имя'",
    ]
    assert [row[3] for row in hidden_errors.take()] == [1, 2]


def test_an_error_said_aloud_is_not_counted_twice():
    from log.log import log

    try:
        raise ValueError("x")
    except ValueError:
        log("Проверка: не вышло", "WARNING")
    log("обычная строка вне ошибки", "INFO")
    assert hidden_errors.take() == []


def test_the_reports_get_them(tmp_path):
    from reports.public import Service

    service = Service(tmp_path, sender=object(), sources=lambda: [])
    _stumble(OSError(5, "C:\\Users\\Ivan\\x.txt занят 17 раз"))
    service._take_hidden_errors()
    rows = [row for row in service.collector.take(force=True) if row["kind"] == "feature"]
    assert [(r["area"], r["name"], r["result"], r["count"]) for r in rows] == [("hidden", f"{__name__}._stumble", "OSError_5", 1)]
    assert "Ivan" not in str(rows)
    hidden_errors.note("blockcheck.strategy_search.probes_of_everything_long.engine._run.<lambda>", ValueError("x"))
    service._take_hidden_errors()
    name = service.collector.take(force=True)[0]["name"]
    assert re.fullmatch(r"[a-z0-9][a-z0-9._]{0,63}", name) and name.endswith("engine._run.lambda"), "так имя принимает сервер"


@pytest.mark.parametrize("name, spent, answer, expected", [
    ("ok", 0, "ok", []),
    ("slow", 5000, "ok", [("telegram.stop", "slow", "")]),
    ("fail", 0, "порт 1353 занят", [("telegram.stop", "fail", "порт # занят")]),
    ("broken", 0, "boom", [("telegram.stop", "broken", "Ошибка программы: boom")]),
])
def test_a_button_that_did_not_work_is_seen(monkeypatch, name, spent, answer, expected):
    from types import SimpleNamespace

    from cli import dispatcher
    from cli.model import CommandFailed
    from reports import public

    sent = []
    monkeypatch.setattr(public, "submit_feature",
                        lambda area, what, result, *, ms=0.0, **fields: sent.append((area, what, result, fields.get("reason", ""))))
    clock = iter([0.0, spent / 1000])
    monkeypatch.setattr(dispatcher.time, "monotonic", lambda: next(clock))

    def stop_now(**_kwargs):
        if name == "fail":
            raise CommandFailed(answer)
        if name == "broken":
            raise ValueError(answer)

    core = SimpleNamespace(telegram_proxy=SimpleNamespace(stop_now=stop_now))
    dispatcher.Dispatcher(core).dispatch(["telegram", "stop", "--step"], from_window=True)
    assert sent == [("command", *row) for row in expected]


def test_a_new_silent_place_is_refused():
    from app.hidden_error_checks import silent_places

    assert silent_places("try:\n    f()\nexcept Exception:\n    pass\n") == [3]
    assert silent_places("try:\n    f()\nexcept:\n    x = 1\n") == [3]
    for body in ("hidden_error()", "log('x')", "raise", "answer = str(exc)"):
        assert silent_places(f"try:\n    f()\nexcept Exception as exc:\n    {body}\n") == []
    assert silent_places("try:\n    f()\nexcept FileNotFoundError:\n    pass\n") == []


def test_the_whole_program_uses_it():
    from app import architecture_checks as checks
    from app.hidden_error_checks import places_without_a_word

    assert places_without_a_word(checks.SRC_ROOT, checks._python_files()) == []


def test_what_is_already_gone_is_no_error(tmp_path):
    """22.0.1.155: a closed engine, an absent preset and a relay that says no goodbye were the longest rows of the list."""
    import asyncio
    from types import SimpleNamespace

    from app.feature_facades.presets import PresetsFeature
    from orchestra.disk_use import written
    from telegram_proxy.proxy.ws import WebSocket

    assert written(2**22 + 12345) is None
    assert PresetsFeature._preset_file_stat_key(tmp_path / "нет.txt") == (0, 0)

    async def rude() -> None:
        raise ConnectionResetError(64, "relay")

    ws = WebSocket.__new__(WebSocket)
    ws.writer = SimpleNamespace(close=lambda: None, wait_closed=rude)
    asyncio.run(ws.close())
    assert hidden_errors.take() == []


def test_ordinary_answers_are_no_errors():
    """The first hour of 22.0.1.154: nearly all rows were a stopped task and a missing key of the registry."""
    import asyncio

    hidden_errors.note("telegram_proxy.proxy.session._relay", asyncio.CancelledError())
    key = FileNotFoundError(2, "Не удается найти указанный файл")
    key.winerror = 2
    hidden_errors.note("platforms.windows.x", key)
    assert hidden_errors.take() == []
    lost = FileNotFoundError(2, "Не удается найти указанный файл", "C:/a.txt")
    lost.winerror = 2
    hidden_errors.note("lists.x", lost)
    assert len(hidden_errors.take()) == 1
