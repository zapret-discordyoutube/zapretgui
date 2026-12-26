"""All profiles switched off by the person: said in words, without «run as administrator» and without three error lines (22.0.1.115)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from profile.launch_validation import NO_ENABLED_PROFILES, launch_trouble_level  # noqa: E402
from winws_runtime.health import startup_error_diagnosis as module  # noqa: E402


def test_the_words_name_the_cause_and_what_to_do(monkeypatch):
    said = []
    monkeypatch.setattr(module, "log", lambda text, level="INFO": said.append(level))
    words = module.publish_startup_diagnosis(module.diagnose_startup_error(RuntimeError(f"Ошибка запуска: {NO_ENABLED_PROFILES}")))
    assert "нет ни одного включённого профиля" in words and "Включите нужный профиль" in words
    assert "администратор" not in words
    assert said == ["INFO"]


def test_other_errors_stay_errors(monkeypatch):
    said = []
    monkeypatch.setattr(module, "log", lambda text, level="INFO": said.append(level))
    module.publish_startup_diagnosis(module.diagnose_startup_error(RuntimeError("что-то сломалось")))
    assert said == ["WARNING"]
    assert launch_trouble_level("Ошибка запуска: что-то сломалось") == "❌ ERROR"
    assert launch_trouble_level(f"Ошибка запуска: {NO_ENABLED_PROFILES}") == "INFO"


def test_hosts_is_not_written_while_the_program_closes(monkeypatch, tmp_path):
    from hosts import hosts
    from utils import unbroken

    target = tmp_path / "hosts"
    target.write_text("127.0.0.1 localhost\n", encoding="utf-8")
    monkeypatch.setattr(hosts, "HOSTS_PATH", target)
    monkeypatch.setattr(unbroken, "_closed", True)
    assert hosts.safe_write_hosts_file("# new\n") is False
    assert target.read_text(encoding="utf-8") == "127.0.0.1 localhost\n"
