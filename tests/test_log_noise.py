"""Предупреждение и ошибка — только о настоящей беде, и одна беда — одна запись (владелец 2026-12-25)."""

from __future__ import annotations

import threading
import time

import pytest

from log.log import global_logger


@pytest.fixture()
def said(monkeypatch):
    rows = []
    monkeypatch.setattr(type(global_logger), "_report_issue", staticmethod(lambda level, message, component=None: rows.append((level, message))))
    monkeypatch.setattr(global_logger, "_said", [], raising=False)
    return rows


def _troubles(rows):
    return [text for level, text in rows if any(word in level for word in ("ERROR", "WARN"))]


def test_one_refused_start_is_one_error(said):
    cause = "winws2 не запустился. Найдена причина: Windows не приняла фильтры обхода (WinDivert): отвечает, что они заняты"
    global_logger.log(cause, "ERROR")
    global_logger.log(f"Не удалось запустить пресет: {cause}", "❌ ERROR")
    global_logger.log(f"Ошибка асинхронного запуска DPI: {cause}", "❌ ERROR")
    global_logger.log(f"❌ Ошибка запуска: {cause}", "WARNING")
    assert _troubles(said) == [cause]
    global_logger.log(cause, "ERROR")  # следующая попытка человека — снова ошибка
    global_logger.log("Не удалось запустить пресет: файл не найден на диске", "❌ ERROR")
    assert len(_troubles(said)) == 3


def test_status_lines_of_a_normal_stop_are_no_warnings(monkeypatch):
    from main import window_actions

    rows = []
    monkeypatch.setattr(window_actions, "log", lambda text, level="INFO": rows.append((level, text)))
    owner = window_actions.WindowActionsMixin.__new__(window_actions.WindowActionsMixin)
    for text in ("🛑 Остановка DPI (прямой winws2)...", "✅ DPI уже был остановлен", "✅ DPI успешно запущен", "❌ Ошибка запуска: нет файла"):
        owner.set_status(text)
    assert [level for level, _text in rows] == ["INFO", "INFO", "INFO", "WARNING"]


def test_the_process_monitor_wakes_up_when_the_program_leaves():
    from winws_runtime.monitoring.process_monitor import ProcessMonitorThread

    monitor = ProcessMonitorThread(interval_ms=60_000, hidden_interval_ms=60_000)
    waited = []
    waiter = threading.Thread(target=lambda: waited.append(monitor._pause_between_scans()))
    waiter.start()
    time.sleep(0.05)
    monitor.requestInterruption()
    waiter.join(2)
    assert waited == [True] and monitor._running is False


def test_a_slow_page_is_a_number_not_a_warning(monkeypatch):
    from app import performance_metrics as metrics

    levels, slow = [], []
    monkeypatch.setattr(metrics, "log", lambda text, level: levels.append(level))
    monkeypatch.setattr("reports.public.submit_feature", lambda *args, **fields: slow.append((args, fields)))
    metrics.log_ui_timing("page", "SERVERS", "constructor", 1223, budget_ms=160)
    metrics.log_ui_timing("page", "SERVERS", "constructor", 100, budget_ms=160)
    assert "WARNING" not in levels and slow == [(("ui", "slow", "5x"), {"ms": 1223, "page": "SERVERS", "stage": "constructor"})]


@pytest.mark.parametrize("code, output, blamed", [
    (2150760458, "windivert: error opening filter: The object is referenced by other objects so cannot be deleted.", False),
    (87, "windivert: error opening filter: The parameter is incorrect.", True),
])
def test_the_address_replacement_is_blamed_only_for_a_wrong_filter(monkeypatch, tmp_path, code, output, blamed):
    # the owner's log 2026-12-22: Windows refused every filter, and the replacement of 3 addresses was switched off for it
    from orchestra import orchestra_runner as module

    monkeypatch.setattr("orchestra.address_redirect.active", lambda path: [("1.1.1.1", "2.2.2.2")])
    runner = module.OrchestraRunner.__new__(module.OrchestraRunner)
    runner.data_path = str(tmp_path)
    runner.last_exit_info = {"exit_code": code, "recent_output": [output]}
    runner._refuse_redirects_if_filter_refused()
    assert bool(getattr(runner, "_redirects_refused", False)) is blamed
