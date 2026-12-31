"""Отказ записать hosts: одно предупреждение на причину, настоящая причина и терпение к антивирусу (отчёты 22.0.1.139–152)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hosts import hosts


@pytest.fixture
def world(monkeypatch, tmp_path):
    target = tmp_path / "hosts"
    target.write_text("127.0.0.1 localhost\n", encoding="utf-8")
    world = SimpleNamespace(answers=[], written=[], lines=[], pauses=[])

    def write(_path, data):
        answer = world.answers.pop(0) if world.answers else None
        if answer is not None:
            error = PermissionError(13, "Отказано в доступе")
            error.winerror = answer
            raise error
        world.written.append(data)

    monkeypatch.setattr(hosts, "HOSTS_PATH", target)
    monkeypatch.setattr(hosts, "_platform_hosts", lambda: SimpleNamespace(encoding="utf-8", write=write, is_read_only=lambda _path: False))
    monkeypatch.setattr(hosts, "_refusals_said", set())
    monkeypatch.setattr(hosts.time, "sleep", world.pauses.append)
    monkeypatch.setattr(hosts, "log", lambda text, level="INFO": world.lines.append((level, text)))
    monkeypatch.setattr("zapret_update.processes.lock_holders", lambda _path: ["avp.exe (C:\\x\\avp.exe)"])
    return world


def test_the_same_refusal_is_one_warning(world):
    world.answers = [5, 5, 5]
    assert [hosts.safe_write_hosts_file("x") for _ in range(4)] == [False, False, False, True]
    assert [level for level, text in world.lines if "Нет прав" in text] == ["WARNING", "INFO", "INFO"]
    assert ("INFO", "Файл hosts снова записывается") in world.lines
    world.answers = [5]
    hosts.safe_write_hosts_file("x")
    assert world.lines[-1][0] == "WARNING", "после удачи новый отказ — снова новость"


def test_a_file_held_for_a_moment_is_written(world):
    world.answers = [32, 33]
    assert hosts.safe_write_hosts_file("x") is True and world.written == [b"x"]
    assert world.pauses == [0.2, 0.5] and all(level == "INFO" for level, _ in world.lines)


def test_a_file_held_for_good_is_no_question_of_rights(world):
    world.answers = [32] * 4
    assert hosts.safe_write_hosts_file("x") is False
    level, text = world.lines[-1]
    assert level == "WARNING" and "avp.exe" in text and "Восстановить права" not in text


def test_the_restore_button_does_not_fail_on_an_old_encoding(monkeypatch, tmp_path):
    from platforms.windows import hosts_file

    target = tmp_path / "hosts"
    target.write_bytes("# комментарий\r\n127.0.0.1 localhost\r\n".encode("cp1251"))
    monkeypatch.setattr(hosts_file, "_run_cmd", lambda *_args: None)
    restore = next(getattr(hosts_file, name) for name in dir(hosts_file) if name.startswith("restore"))
    assert restore(target)[0] is True


def test_an_address_the_browser_complained_about_is_asked_again(monkeypatch):
    from hosts import address_engine, commands, proxy_domains
    from hosts.address_probe import ALIVE, Probe

    asked = []
    monkeypatch.setattr("hosts.address_probe.check_address", lambda address, host, front="": asked.append(address) or Probe(ALIVE, 1.0))
    monkeypatch.setattr(proxy_domains, "get_engine_overlay", dict)
    monkeypatch.setattr(proxy_domains, "load_shipped_catalog", lambda: None)
    monkeypatch.setattr(proxy_domains, "relay_addresses_of", lambda _catalog: frozenset())
    monkeypatch.setattr(commands, "_PROBE_CACHE", {})

    def check_selection(_active, *, probe, **_kwargs):
        probe("1.2.3.4", "youtube.com", "")
        return None, address_engine.EngineReport()

    monkeypatch.setattr(address_engine, "check_selection", check_selection)
    for accused in ((), (), {"1.2.3.4"}):
        commands.check_addresses({}, why="user", accused=accused)
    assert asked == ["1.2.3.4", "1.2.3.4"], "второй раз — из памяти, а после жалобы — заново"
