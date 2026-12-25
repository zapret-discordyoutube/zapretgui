"""Тип и критичность в журнале и отчёте (владелец 2026-12-26: «логи должны явно показывать тип»)."""

import re

import pytest

from log import problem_types
from log.problem_types import classify, classify_report


@pytest.mark.parametrize("level, place, message, code, severity", [
    ("warning", "ui.ui_freeze_watchdog._log", "Вся программа стояла 5.0с, вместе с фоновыми потоками", "window.stall", "warning"),
    ("error", "winws_runtime.runners.runner_base._publish", "winws2 не запустился. Найдена причина: Драйвер обхода (WinDivert) сейчас выгружается", "driver", "error"),
    ("warning", "app.feature_facades.runtime_parts.observe", "Обнаружен посторонний winws рядом с работающим Zapret — два обхода DPI конфликтуют за WinDivert", "driver.conflict", "warning"),
    ("error", "winws_runtime.runtime.preset_launch_service._check", "Файлы программы удалены после установки: Не хватает: Monkey64.sys", "files.lost", "critical"),
    ("warning", "winws_runtime.runtime.restart_flow.finished", "Смена пресета отложена: Открыта игра с защитой Easy Anti-Cheat", "game.protection", "warning"),
    ("warning", "hosts.hosts.safe_read", "Нет доступа к файлу hosts ([Errno 13] Permission denied)", "rights", "warning"),
    ("warning", "hosts.hosts.apply", "Hosts: у сервисов JetBrains часть имён осталась без посредника", "hosts", "warning"),
    ("warning", "dns.runtime.apply_dns", "DNS: Сервер 1.2.3.4 не отвечает из вашей сети", "dns", "warning"),
    ("error", "updater.download.service.run", "Обновление не установлено: Не удалось узнать новейшую версию", "update", "error"),
    ("warning", "winws_runtime.runners.zapret2_runner._dry", "winws2 упал на проверке пресета (0xC0000005)", "core.crash", "warning"),
    ("error", "winws_runtime.runners.runner_base._exit", "winws2.exe неожиданно завершился во время работы", "core.exit", "error"),
    ("error", "threading.run", "Прошлый запуск (PID 6912) упал: код c0000005", "app.crash", "critical"),
    ("warning", "config.window_geometry_store.save", "Ошибка сохранения состояния: disk I/O error", "disk", "warning"),
    ("error", "platforms.linux.runner._fail", "You are not in the zapretgui group", "core.start", "error"),
    ("warning", "some.module.f", "Что-то совсем незнакомое", "other", "warning"),
])
def test_every_known_trouble_has_its_type(level, place, message, code, severity):
    found = classify(level, message, place)
    assert (found.type, found.severity) == (code, severity)


def test_every_rule_has_a_title_and_the_shared_codes_are_there():
    assert {rule[0] for rule in problem_types._RULES} <= set(problem_types.TITLES)
    # общие с Zapret KVN: одна и та же беда в обеих программах зовётся одинаково
    assert {"core.exit", "core.config", "window.stall", "app.crash", "rights", "disk", "network.lost", "dns", "update", "subscription",
            "other"} <= set(problem_types.TITLES)


def test_the_journal_line_and_the_report_say_the_same(tmp_path):
    from log.log import Logger
    from reports.collector import Collector

    logger = Logger(str(tmp_path / "app.log"), redirect_stdio=False, run_cleanup=False)
    logger.log("Обычная строка", "INFO")
    logger.log("Драйвер WinDivert занят", "❌ ERROR")
    logger.flush_pending(timeout=2.0)
    text = logger.recent_text()
    logger.shutdown()
    assert re.search(r"\] \[INFO\] Обычная строка", text)
    assert "[❌ ERROR] [Драйвер обхода · driver · Ошибка] Драйвер WinDivert занят" in text

    collector = Collector()
    collector.add_log_error("error", "Драйвер WinDivert занят", "winws_runtime.x.f")
    row = next(e for e in collector.take(force=True) if e.get("kind") == "error")
    assert (row["problem"], row["severity"]) == ("driver", "error")


def test_exceptions_and_the_words_of_the_engine():
    assert classify_report("AttributeError", "x", [], False).severity == "critical"
    assert classify_report("engine.error", "lua: attempt to index nil", ["winws2"], False).type == "core.complaint"
