"""E2E: the real program runs (hidden window, its own folder), and everything is done the way an agent does it: by commands.

A command is what a button gives, so this drives the core through the same door as the window. The engine is not started here
(it needs root and a filtered network): that part is checked on win10 with exe\\zapret-cli.exe.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT.parent / "private_zapretgui"
START_TIMEOUT_S = 60

pytestmark = [
    pytest.mark.skipif(sys.platform == "win32", reason="the program starts from source only outside Windows"),
    pytest.mark.skipif(not PRIVATE.is_dir(), reason="needs private_zapretgui for the catalogs of the program"),
]


class Program:
    def __init__(self, base: Path, *, script: Path = ROOT / "src" / "main.py", extra_env: dict | None = None) -> None:
        self.root = base / "root"
        run = base / "run"  # a Unix socket path must be short, so the folder is directly in /tmp
        run.mkdir(mode=0o700)
        self.env = {
            **os.environ,
            "HOME": str(base), "XDG_RUNTIME_DIR": str(run), "ZAPRET_DEV_ROOT": str(self.root),
            "PYTHONPATH": str(ROOT / "src"), "QT_QPA_PLATFORM": "offscreen", **(extra_env or {}),
        }
        subprocess.run([sys.executable, str(ROOT / "scripts" / "prepare_dev_root.py"), str(self.root)], check=True, capture_output=True, env=self.env)
        self.output = (base / "output.txt").open("wb")
        self.process = subprocess.Popen([sys.executable, str(script)], env=self.env, stdout=self.output, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + START_TIMEOUT_S
        while self.call("version")["code"] == 3:
            assert self.process.poll() is None, "the program died at start"
            assert time.monotonic() < deadline, "the program did not open the command channel"
            time.sleep(0.3)
        # a test program must not send its journals to the real server of the reports
        assert self.call("reports", "auto", "off")["ok"] and self.call("reports", "status")["data"]["enabled"] is False

    def call(self, *words: str) -> dict:
        done = subprocess.run(
            [sys.executable, str(ROOT / "src" / "main.py"), "--cli", *words, "--json"], env=self.env, capture_output=True, text=True, timeout=90,
        )
        if done.returncode == 3:
            return {"ok": False, "code": 3, "message": done.stderr.strip(), "data": {}}
        answer = json.loads(done.stdout)
        assert answer["code"] == done.returncode
        return answer

    def preset_text(self) -> str:
        return self.call("preset", "show")["data"]["source"]

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(10)
        self.output.close()


@pytest.fixture(scope="module")
def program():
    base = Path(tempfile.mkdtemp(prefix="zg-e2e-", dir="/tmp"))
    running = None
    try:
        running = Program(base)
        yield running
    finally:
        if running is not None:
            running.close()
        shutil.rmtree(base, ignore_errors=True)


def test_the_program_lives_through_a_whole_session_of_commands(program) -> None:
    status = program.call("status")["data"]
    assert status["window_answers"] is True and status["mode"] == "zapret2_mode"

    # a preset: found by a loose name, remembered, seen by status
    listed = program.call("preset", "list")["data"]
    assert len(listed["presets"]) > 50 and listed["selected"] == status["preset"]
    other = next(row["file"] for row in listed["presets"] if not row["selected"] and row["kind"] == "builtin")
    assert program.call("preset", "select", other)["data"]["preset"] == other
    assert program.call("status")["data"]["preset"] == other
    assert program.call("preset", "select", other)["data"]["already"] is True
    assert program.call("preset", "select", status["preset"])["ok"]

    # a profile: every change is in the text of the preset, which is what the engine reads
    before = program.preset_text()
    rows = {row["name"]: row for row in program.call("profile", "list")["data"]["profiles"]}
    name = "Steam"
    assert rows[name]["enabled"] is True
    assert program.call("profile", "off", name)["ok"]
    off = program.preset_text()
    assert off != before
    assert program.call("profile", "on", name)["ok"]
    rows = {row["name"]: row for row in program.call("profile", "list", name)["data"]["profiles"]}
    assert rows[name]["enabled"] is True
    assert program.call("profile", "copy", name)["ok"]
    assert len(program.call("profile", "list", name)["data"]["profiles"]) == 2
    for _ in range(2):
        names = [row["name"] for row in program.call("profile", "list", name)["data"]["profiles"]]
        assert program.call("profile", "delete", names[-1])["ok"]
    assert program.call("profile", "list", name)["data"]["profiles"] == []
    assert program.preset_text().count("--new") == before.count("--new") - 1

    # an unclear name changes nothing
    text = program.preset_text()
    refused = program.call("profile", "off", "YouTube")
    assert refused["code"] == 1 and len(refused["data"]["candidates"]) > 1
    assert program.preset_text() == text


def test_an_agent_finds_the_guide_in_the_folder_and_every_command_in_it_is_real(program) -> None:
    guide = (program.root / "AGENTS.md").read_text(encoding="utf-8")
    known = {row["command"] for row in program.call("help")["data"]["commands"]}
    given = [line.split(maxsplit=1)[1] for line in guide.splitlines() if line.startswith("exe\\zapret-cli.exe ")]
    assert len(given) > 5
    for line in given:
        assert any(line == name or line.startswith(name + " ") for name in known), line
    preset = next(line.split('"')[1] for line in given if line.startswith("preset select"))
    assert program.call("preset", "select", preset)["ok"], "the preset of the example must exist"


def test_dns_and_hosts_are_read_and_own_servers_are_kept(program) -> None:
    assert program.call("dns", "status")["ok"]
    assert len(program.call("dns", "list")["data"]["servers"]) > 20
    assert len(program.call("hosts", "list")["data"]["services"]) > 20

    assert program.call("dns", "own", "save", "Мой сервер", "--ip", "10.20.30.40")["ok"]
    assert [row["ipv4"] for row in program.call("dns", "list", "мой сервер")["data"]["servers"]] == [["10.20.30.40"]]
    assert program.call("dns", "own", "save", "Плохой", "--ip", "не адрес")["code"] == 1
    assert program.call("dns", "own", "delete", "Мой сервер")["ok"]
    assert program.call("dns", "list", "мой сервер")["data"]["servers"] == []

    for word, value in (("off", False), ("on", True)):
        assert program.call("dns", "doh", word)["ok"]
        assert program.call("dns", "status")["data"]["doh_enabled"] is value
    for word, value in (("off", False), ("on", True)):
        assert program.call("dns", "spare", word)["data"]["enabled"] is value
        assert program.call("dns", "status")["data"]["spare"] == {"enabled": value, "server": "", "since": 0.0}


def test_the_settings_of_the_program_are_changed_and_remembered(program) -> None:
    def _values() -> dict:
        return {row["name"]: row["value"] for row in program.call("settings", "list")["data"]["settings"]}

    before = _values()
    name = "start-bypass-with-program"
    for word, value in (("off", False), ("on", True)):
        assert program.call("settings", "set", name, word)["data"]["value"] is value
        assert _values() == {**before, name: value}
    assert program.call("settings", "set", "close-button", "minimize_only")["ok"]
    assert _values()["close-button"] == "minimize_only"
    assert program.call("settings", "set", name, "maybe")["code"] == 2
    assert program.call("mode", "show")["data"]["mode"] == "zapret2"
    assert program.call("mode", "set", "nothing")["code"] == 2


def test_the_telegram_proxy_really_listens_and_its_secret_stays_out_of_the_journal(program) -> None:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    def _open() -> bool:
        with socket.socket() as client:
            client.settimeout(2)
            return client.connect_ex(("127.0.0.1", port)) == 0

    secret = "0123456789abcdef0123456789abcdef"
    assert program.call("telegram", "stop")["ok"], "it may have started together with the program"
    assert program.call("telegram", "set", "host", "127.0.0.1")["ok"]
    assert program.call("telegram", "set", "port", str(port))["data"]["value"] == port
    answer = program.call("telegram", "set", "secret", secret)
    assert answer["ok"] and secret not in json.dumps(answer)
    assert not _open()
    assert program.call("telegram", "start")["ok"], program.call("log", "40")["message"]
    status = program.call("telegram", "status")["data"]
    assert status["running"] is True and status["port"] == port and _open()
    assert program.call("telegram", "restart")["ok"] and _open()
    assert program.call("telegram", "stop")["ok"]
    assert program.call("telegram", "status")["data"]["running"] is False and not _open()
    assert secret not in "\n".join(program.call("log", "2000")["data"]["lines"])


def test_fakes_and_update_settings(program, tmp_path) -> None:
    assert len(program.call("fakes", "list")["data"]["fakes"]) > 5
    source = tmp_path / "my.bin"
    source.write_bytes(bytes(range(64)))
    assert program.call("fakes", "add", "e2e_fake", "--from", str(source))["ok"]
    assert [row["is_user"] for row in program.call("fakes", "list", "e2e_fake")["data"]["fakes"]] == [True]
    assert program.call("fakes", "delete", "e2e_fake")["ok"]
    assert program.call("fakes", "list", "e2e_fake")["data"]["fakes"] == []

    before = program.call("update", "status")["data"]["auto_update"]
    for word, value in (("off", False), ("on", True)):
        assert program.call("update", "set", "auto", word)["ok"]
        assert program.call("update", "status")["data"]["auto_update"] is value
    program.call("update", "set", "auto", "on" if before else "off")
    assert program.call("update", "skip", "99.0")["ok"] and program.call("update", "status")["data"]["skipped_version"] == "99.0"
    assert program.call("update", "skip")["ok"] and program.call("update", "status")["data"]["skipped_version"] == ""


def test_a_preset_of_ones_own_and_a_ready_strategy(program, tmp_path) -> None:
    start = program.call("preset", "current")["data"]["preset"]
    made = program.call("preset", "copy", start, "--to", "e2e copy")["data"]["preset"]
    assert program.call("preset", "select", made)["ok"]

    rows = program.call("profile", "strategies", "Twitch")["data"]["strategies"]
    other = next(row for row in rows if not row["selected"] and row["id"] not in {"none", "custom"})
    before = program.preset_text()
    assert program.call("profile", "strategy", "Twitch", "--set", other["id"])["ok"]
    after = {row["id"]: row["selected"] for row in program.call("profile", "strategies", "Twitch")["data"]["strategies"]}
    assert after[other["id"]] is True and program.preset_text() != before

    target = tmp_path / "saved.txt"
    saved = program.call("preset", "export", made, "--to", str(target))
    assert saved["ok"], saved["message"]
    target = Path(saved["data"]["file"])
    assert target.stat().st_size > 1000
    renamed = program.call("preset", "rename", made, "--to", "e2e renamed")["data"]["preset"]
    assert program.call("preset", "current")["data"]["preset"] == renamed
    added = program.call("preset", "import", "e2e import", "--from", str(target))["data"]["preset"]
    assert program.call("preset", "select", start)["ok"]
    for name in (renamed, added):
        assert program.call("preset", "delete", name)["ok"]
    assert program.call("preset", "list", "e2e")["data"]["presets"] == []


def test_a_profile_is_read_and_changed_in_words(program, tmp_path) -> None:
    start = program.call("preset", "current")["data"]["preset"]
    made = program.call("preset", "new", "e2e words")["data"]["preset"]
    assert program.call("preset", "select", made)["ok"]
    try:
        shown = program.call("profile", "show", "Twitch")["data"]
        assert shown["text"] in program.preset_text() and shown["strategy"]

        # the sites of the profile: the person's own part of its list
        before = program.call("profile", "sites", "Twitch")["data"]
        added = program.call("profile", "sites", "Twitch", "--add", "e2e-one.example,e2e-two.example")
        assert added["ok"], added["message"]
        assert added["data"]["own"] == [*before["own"], "e2e-one.example", "e2e-two.example"] and added["data"]["built_in"] == before["built_in"]
        assert program.call("profile", "sites", "Twitch", "--add", "не сайт!")["code"] == 1
        assert program.call("profile", "sites", "Twitch", "--remove", "absent.example")["code"] == 1
        assert program.call("profile", "sites", "Twitch", "--remove", "e2e-one.example,e2e-two.example")["data"]["own"] == before["own"]

        # its settings, its text and its place in the preset
        assert program.call("profile", "set", "Twitch", "--out-range", "-n7")["ok"]
        changed = program.call("profile", "show", "Twitch")["data"]
        assert changed["out_range"] == "-n7" and changed["filter_value"] == shown["filter_value"] and changed["in_range"] == shown["in_range"]
        source = tmp_path / "profile.txt"
        source.write_text(shown["text"], encoding="utf-8")
        assert program.call("profile", "write", "Twitch", "--from", str(source))["ok"]
        assert program.call("profile", "show", "Twitch")["data"]["text"] == shown["text"]
        names = [row["name"] for row in program.call("profile", "list")["data"]["profiles"]]
        first = next(name for name in names if name != "Twitch" and names.count(name) == 1)
        assert program.call("profile", "move", "Twitch", "--before", first)["ok"]
        assert program.call("profile", "move", "Twitch")["code"] == 2

        strategies = program.call("profile", "strategies", "Twitch")["data"]["strategies"]
        chosen = next(row for row in strategies if row["id"] not in {"none", "custom"})
        assert program.call("profile", "mark", "Twitch", "--strategy", chosen["id"], "--as", "works")["ok"]
        assert program.call("profile", "mark", "Twitch", "--strategy", chosen["id"], "--as", "clear")["ok"]

        # a profile of one's own
        assert program.call("profile", "new", "E2E own", "--protocol", "tcp", "--ports", "8443")["ok"]
        assert program.call("profile", "change", "E2E own", "--to", "E2E mine", "--protocol", "udp", "--ports", "8444")["ok"]
        assert program.call("profile", "on", "E2E mine")["ok"]
        assert [row["enabled"] for row in program.call("profile", "list", "E2E mine")["data"]["profiles"]] == [True]
        assert "E2E mine" in program.call("profile", "show", "E2E mine")["data"]["text"]
        assert program.call("profile", "delete", "E2E mine")["ok"]
        assert program.call("profile", "forget", "E2E mine")["ok"] and program.call("profile", "forget", "E2E mine")["code"] == 1

        # the switches and the rule of the preset
        for word, value in (("on", True), ("off", False)):
            assert program.call("preset", "options", "debug-log", word)["data"]["options"]["debug-log"] is value
        rule = program.call("preset", "programs", "skip", "game.exe")["data"]
        assert rule == {"rule": "skip", "programs": ["game.exe"]} and "game.exe" in program.preset_text()
        assert program.call("preset", "programs", "off")["data"]["rule"] == "off"

        # the text of the preset as a file
        whole = tmp_path / "preset.txt"
        whole.write_text(program.preset_text() + "\n# e2e line\n", encoding="utf-8")
        assert program.call("preset", "write", made, "--from", str(whole))["ok"] and "# e2e line" in program.preset_text()
        whole.write_text("not a preset", encoding="utf-8")
        assert program.call("preset", "write", made, "--from", str(whole))["code"] == 1 and "# e2e line" in program.preset_text()
        assert program.call("preset", "pin", made)["data"]["result"] is True and program.call("preset", "rate", made, "--stars", "5")["ok"]
        assert program.call("preset", "unlink", made)["code"] == 1 and program.call("preset", "sync", made)["code"] == 1
        assert program.call("preset", "reset-all")["code"] == 2, "without --yes nothing is reset"
    finally:
        assert program.call("preset", "select", start)["ok"]
        assert program.call("preset", "delete", made)["ok"]


def test_the_look_is_changed_from_outside_and_the_window_stays_alive(program) -> None:
    def _look() -> dict:
        return {row["name"]: row["value"] for row in program.call("look", "list")["data"]["look"]}

    before = _look()
    changes = {
        "theme": ("light", "light"), "language": ("en", "en"), "opacity": ("80", 80), "accent": ("#ff8800", "#ff8800"), "tint": ("on", True),
        "tint-strength": ("20", 20), "icons": ("windows11_fluent", "windows11_fluent"), "animations": ("off", False), "smooth-scroll": ("on", True),
        "live-animations": ("off", False),
    }
    for name, (word, value) in changes.items():
        assert program.call("look", "set", name, word)["ok"], name
        assert _look()[name] == value, name
    assert program.call("look", "set", "garland", "on")["code"] == 1  # Premium
    for name in changes:
        if before[name] is not None:
            word = {True: "on", False: "off"}.get(before[name], str(before[name])) if isinstance(before[name], bool) else str(before[name])
            assert program.call("look", "set", name, word)["ok"], name
    assert program.call("status")["data"]["window_answers"] is True


def test_the_small_sections_answer(program, tmp_path) -> None:
    assert len(program.call("open", "list")["data"]["places"]) > 15
    assert program.call("open", "url", "file:///etc/passwd")["code"] == 2
    assert program.call("telegram", "hosts", "nothing")["code"] == 2
    assert program.call("settings", "set", "restart-discord", "off")["data"]["value"] is False
    assert program.call("settings", "set", "restart-discord", "on")["data"]["value"] is True
    assert program.call("update", "clear-sharing")["ok"]
    journal = tmp_path / "winws.txt"
    journal.write_text("nothing of the engine\n", encoding="utf-8")
    assert program.call("log", "winws", "--from", str(journal))["data"]["packets"] == 0
    assert program.call("log", "winws", "--from", str(tmp_path / "absent"))["code"] == 2
    errors = [line for line in program.call("log", "3000")["data"]["lines"] if "ERROR" in line and "Команда" not in line]
    # there is no engine beside a test program; anything else is a mistake of ours
    assert [line for line in errors if "Служба обхода Zapret" not in line] == []


def test_the_orchestrator_keeps_the_decisions_of_a_person(program) -> None:
    strategy = program.call("orchestra", "strategies", "tls")["data"]["strategies"][0][0]
    assert program.call("orchestra", "pin", "example.org", "tls", strategy)["ok"]
    assert strategy in json.dumps(program.call("orchestra", "sites", "example.org")["data"], ensure_ascii=False)
    assert program.call("orchestra", "unpin", "example.org", "tls")["ok"]
    assert program.call("orchestra", "ban", "example.org", "tls", strategy)["ok"]
    assert len(program.call("orchestra", "bans", "example.org")["data"]["bans"]) == 1
    assert program.call("orchestra", "unban", "example.org", "tls", strategy)["ok"]
    assert program.call("orchestra", "bans", "example.org")["data"]["bans"] == []
    assert program.call("orchestra", "pin", "example.org", "nothing", strategy)["code"] == 1

    assert program.call("orchestra", "skip", "add", "example.org")["ok"]
    assert "example.org" in program.call("orchestra", "settings")["data"]["settings"]["whitelist_user"]
    assert program.call("orchestra", "skip", "add", "example.org")["code"] == 1
    assert program.call("orchestra", "skip", "remove", "example.org")["ok"]

    before = program.call("orchestra", "settings")["data"]["settings"]
    assert program.call("orchestra", "rules", "4", "5")["ok"] and program.call("orchestra", "rules", "0", "x")["code"] == 2
    assert program.call("orchestra", "programs", "skip", "game.exe")["ok"] and program.call("orchestra", "programs", "only")["code"] == 2
    assert program.call("orchestra", "debug", "on")["ok"] and program.call("orchestra", "debug", "maybe")["code"] == 2
    now = program.call("orchestra", "settings")["data"]["settings"]
    assert (now["lock_successes"], now["unlock_fails"], now["programs_mode"], now["programs"], now["debug_log"]) == (4, 5, "skip", ["game.exe"], True)
    assert program.call("orchestra", "programs", "off")["ok"] and program.call("orchestra", "debug", "off")["ok"]
    assert program.call("orchestra", "settings")["data"]["settings"]["debug_log"] is False
    assert program.call("orchestra", "rules", str(before["lock_successes"]), str(before["unlock_fails"]))["ok"]
    assert program.call("orchestra", "stats", "example.org", "tls")["data"]["stats"] == []
    assert program.call("orchestra", "logs")["ok"] and program.call("orchestra", "log", "absent")["code"] == 1
    assert program.call("orchestra", "delete-log", "absent")["code"] == 1 and program.call("orchestra", "receive-knowledge")["code"] == 2


def test_the_folders_of_the_lists_and_the_past_checks(program) -> None:
    preset = program.call("preset", "current")["data"]["preset"]
    for section, item in (("preset", preset), ("profile", "Twitch")):
        def _names(section=section) -> list[str]:
            return [row["name"] for row in program.call(section, "folder")["data"]["folders"]]

        before = _names()
        assert program.call(section, "folder", "new", "E2E папка")["ok"] and "E2E папка" in _names()
        assert program.call(section, "folder", "put", item, "--folder", "E2E папка")["data"]["moved"] is True
        assert program.call(section, "folder", "rename", "E2E папка", "--to", "E2E другая")["ok"]
        assert program.call(section, "folder", "delete", "E2E другая")["ok"] and _names() == before
        assert program.call(section, "folder", "put", item, "--folder", "нет такой")["code"] == 1
    for kind in ("sites", "domain", "dns", "servers"):
        assert program.call("check", "past", kind)["ok"]
    assert program.call("check", "past", "nothing")["code"] == 2 and program.call("check", "past", "sites", "999")["code"] == 1
    assert program.call("update", "sharing")["ok"]


def test_the_window_is_led_by_commands(program, tmp_path) -> None:
    pages = program.call("window", "pages")["data"]["pages"]
    assert len(pages) > 20 and len({row["name"] for row in pages}) == len(pages)
    for name in ("appearance", "hosts", "logs"):
        assert program.call("window", "open", name)["data"]["page"] == name
        assert program.call("window", "status")["data"]["page"] == name
    picture = tmp_path / "window.png"
    shot = program.call("window", "shot", "--to", str(picture))
    assert shot["ok"] and shot["data"]["width"] > 600 and picture.read_bytes().startswith(b"\x89PNG")
    assert program.call("window", "shot", "--to", "relative.png")["code"] == 2
    assert program.call("window", "open", "nothing like that")["code"] == 1
    program.call("window", "hide")  # there may be no tray here
    assert program.call("window", "show")["ok"] and program.call("window", "status")["data"]["visible"] is True


def test_the_last_words_of_the_pages(program, tmp_path) -> None:
    # the text of a preset is checked before it is written
    assert program.call("preset", "check")["ok"], program.call("preset", "check")["message"]
    bad = tmp_path / "bad.txt"
    bad.write_text(program.preset_text() + "\n--no-such-option=1\n", encoding="utf-8")
    found = program.call("preset", "check", "--from", str(bad))
    assert found["code"] == 1 and any("no-such-option" in row["message"] for row in found["data"]["problems"])
    bad.write_text("hello", encoding="utf-8")
    assert program.call("preset", "check", "--from", str(bad))["code"] == 1

    secret = "0123456789abcdef0123456789abcdef"
    program.call("telegram", "set", "secret", secret)
    assert program.call("telegram", "link")["data"]["link"].startswith("tg://")
    assert secret not in "\n".join(program.call("log", "2000")["data"]["lines"])
    assert program.call("hosts", "all", "no such profile")["code"] == 1
    assert program.call("orchestra", "home", "127.0.0.1")["ok"] and program.call("orchestra", "home")["code"] == 2
    for section in ("preset", "profile"):
        assert program.call(section, "folder", "new", "E2E край")["ok"]
        assert program.call(section, "folder", "up", "E2E край")["ok"]
        assert program.call(section, "folder", "reset")["ok"]
        assert "E2E край" not in [row["name"] for row in program.call(section, "folder")["data"]["folders"]]


def test_ten_callers_at_once_all_get_their_answer(program) -> None:
    with ThreadPoolExecutor(10) as pool:
        answers = list(pool.map(lambda _index: program.call("status"), range(10)))
    assert all(answer["ok"] for answer in answers)


def test_a_start_without_an_engine_ends_with_the_reason_and_the_journal_has_the_command(program) -> None:
    answer = program.call("start", "--timeout", "40")
    assert answer["code"] == 1 and answer["data"]["phase"] == "failed" and answer["data"]["last_error"]
    lines = program.call("log", "300")["data"]["lines"]
    assert any("⌨ Команда (zapret-cli) «start --timeout 40 --json»: код 1" in line for line in lines)


def test_exit_answers_and_then_the_program_is_gone(program) -> None:
    assert program.call("exit")["ok"]
    assert program.process.wait(20) == 0
    assert program.call("status")["code"] == 3
