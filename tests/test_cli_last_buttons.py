"""The buttons that became commands last: Zapret for a check, the checks of Telegram Proxy, the update, the request for help.

Real pieces: the adapter of the page, the worker of the core, the command, the dispatcher. The core below is a recorder.
"""

from __future__ import annotations

import json
import os
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QObject, pyqtSignal  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from cli.bus import CommandBus  # noqa: E402
from cli.core_port import CliCore  # noqa: E402
from cli.dispatcher import Dispatcher  # noqa: E402

_KEPT = {"app": QApplication.instance() or QApplication([])}


@pytest.fixture(autouse=True)
def _any_thread(monkeypatch):
    monkeypatch.setattr("core.background.ui_thread_guard.ensure_background_thread", lambda _what: None)


def _bus(**sections) -> CommandBus:
    ui_state = SimpleNamespace(post_to_ui_thread=lambda action: action())
    core = CliCore(**{"presets": None, "profile": None, "runtime": None, "ui_state": ui_state, **sections})
    return CommandBus(Dispatcher(core))


def _outside(bus, *words) -> dict:
    code, text = bus.dispatcher.execute([*words, "--json"])
    answer = json.loads(text)
    assert answer["code"] == code
    return answer


def _wait_for(ready, seconds: float = 5.0) -> None:
    import time

    until = time.monotonic() + seconds
    while not ready() and time.monotonic() < until:
        time.sleep(0.01)


def _heard(worker, *signals) -> list:
    said: list = []
    for name in signals:
        getattr(worker, name).connect(lambda *args, name=name: said.append((name, args[-1])))
    worker.run()
    return said


# ---- Zapret for a check


def test_a_check_switches_zapret_without_ending_itself() -> None:
    from ui.section_commands import BlockcheckCommands

    pressed: list[str] = []
    runtime = SimpleNamespace(start=lambda: pressed.append("start"), stop=lambda: pressed.append("stop") or False)
    page = BlockcheckCommands(_bus(runtime=runtime), object())
    assert page.switch_engine(True) is True
    assert page.switch_engine(False) is False  # the core refused, and the page says so
    assert pressed == ["start", "stop"]


# ---- Telegram Proxy


@pytest.fixture
def proxy():
    from app.feature_facades.telegram_proxy import TelegramProxyFeature

    calls: list = []
    entry = SimpleNamespace(host="kws2.example.org", ok=False, error="timeout")
    result = SimpleNamespace(ok=False, entries=(entry,), summary=lambda: "Не отвечает: 0 из 1.")
    manager = SimpleNamespace(port=1353, is_running=True, apply_upstream_config=lambda config: calls.append(("upstream", config)) or True)
    settings = SimpleNamespace(port=1353, cloudflare_domains=("kws2.example.org",), cloudflare_worker_domains=())

    def _diagnose(*, proxy_port, progress_callback=None):
        calls.append(("diagnose", proxy_port))
        if progress_callback is not None:
            progress_callback("half")
        return "Всё работает"

    answers = {
        "run_diagnostics": _diagnose,
        "check_cloudflare_connectivity": lambda kind, domains, *, timeout: calls.append(("cloudflare", kind, tuple(domains))) or result,
        "check_relay_reachable": lambda *, timeout: {"reachable": True, "ms": 41.0},
        "check_relay_http": lambda: True,
        "append_log_line": lambda _line: None,
        "get_proxy_manager": lambda: manager,
        "build_upstream_config": lambda: "config",
        "load_page_initial_state": lambda: SimpleNamespace(settings=settings),
    }
    fields = [name for name in TelegramProxyFeature.__dataclass_fields__ if not name.startswith("_")]
    return SimpleNamespace(feature=TelegramProxyFeature(**{name: answers.get(name) for name in fields}), calls=calls)


def test_the_checks_of_the_telegram_pages_are_commands_and_answer_from_outside(proxy) -> None:
    from telegram_proxy.ui.telegram_commands import TelegramProxyCommands

    bus = _bus(telegram_proxy=proxy.feature)
    page = TelegramProxyCommands(bus, proxy.feature)
    given: list[str] = []
    real = bus.dispatcher._for_journal
    with patch.object(type(bus.dispatcher), "_for_journal", staticmethod(lambda words: given.append(" ".join(words)) or real(words))):
        assert _heard(page.create_diagnostics_worker(proxy_port=1353), "progress", "completed") == [("progress", "half"), ("completed", "Всё работает")]
        cloudflare = _heard(page.create_cloudflare_check_worker(1, kind="domain", domains=("a.org",)), "completed", "failed")
        assert cloudflare[0][0] == "completed" and cloudflare[0][1].ok is False  # a bad answer is a result for the page, not a failure
        with patch("telegram_proxy.runtime.workers.time.sleep", lambda _s: None):
            assert _heard(page.create_relay_check_worker(generation=1, get_zapret_running=lambda: True), "completed") == [("completed", {"status": "ok", "ms": 41.0})]
        assert _heard(page.create_upstream_apply_worker(manager=None), "completed") == [("completed", True)]
    assert given == ["telegram check", "telegram check-cloudflare -- domain", "telegram relay", "telegram apply-upstream"]
    assert ("upstream", "config") in proxy.calls

    assert _outside(bus, "telegram", "check")["ok"]
    refused = _outside(bus, "telegram", "check-cloudflare")
    assert refused["code"] == 1 and refused["data"]["entries"][0]["host"] == "kws2.example.org"
    assert proxy.calls[-1] == ("cloudflare", "domain", ("kws2.example.org",))
    assert _outside(bus, "telegram", "check-cloudflare", "moon")["code"] == 2


# ---- an animation, off and on again


def test_the_animations_work_after_they_were_off() -> None:
    """Until 26.12.2026 every QPropertyAnimation raised TypeError after the switch «Анимации интерфейса» was turned off and on."""
    from PyQt6.QtCore import QPropertyAnimation

    from ui.animation_policy import apply_process_animation_fallback

    class Thing(QObject):
        pass

    thing = Thing()
    for _round in range(2):
        apply_process_animation_fallback(False)
        still = QPropertyAnimation(thing, b"objectName")
        still.start()
        assert still.duration() == 0
        apply_process_animation_fallback(True)
        moving = QPropertyAnimation(thing, b"objectName")
        moving.setDuration(500)
        moving.start()
        assert moving.duration() == 500
        moving.stop()


# ---- the update


class Installer(QObject):
    launched = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, *, error: str = "", busy: bool = False) -> None:
        super().__init__()
        self.error, self.is_busy, self.started = error, busy, []

    def start(self, version, *, splash=None, start_in_tray=False) -> bool:
        if self.is_busy:
            return False
        self.started.append((version, splash, start_in_tray))
        self.failed.emit(self.error) if self.error else self.launched.emit()
        return True


def _updater(installer, *, has_update: bool = True):
    remembered: list = []
    return SimpleNamespace(
        begin_update_check=lambda *, source: 1, finish_update_check=lambda *_a, **_k: True,
        run_startup_update_check=lambda *, asked: {"has_update": has_update, "version": "22.9.9.9", "release_history": ({"version": "22.9.9.9"},), "error": None},
        install_service=lambda _actions: installer, remember_whats_new=lambda version, history: remembered.append((version, len(history))), remembered=remembered,
    )


def _update_bus(updater) -> CommandBus:
    runtime = SimpleNamespace(
        launch_control=SimpleNamespace(exit_for_update=lambda **_k: None), is_any_running=None, shutdown_sync_from_worker=None,
        is_available=None, restart=None,
    )
    return _bus(updater=updater, runtime=runtime)


def test_an_agent_installs_the_new_version_and_hears_how_it_went() -> None:
    installer = Installer()
    updater = _updater(installer)
    answer = _outside(_update_bus(updater), "update", "install", "--tray")
    assert answer["ok"] and answer["data"] == {"installing": True, "version": "22.9.9.9"}
    assert installer.started == [("22.9.9.9", None, True)] and updater.remembered == [("22.9.9.9", 1)]

    seen = _outside(_update_bus(_updater(Installer())), "update", "check")["data"]
    assert seen["version"] == "22.9.9.9" and "release_history" not in seen  # tens of kilobytes: «update news» gives them

    broken = _outside(_update_bus(_updater(Installer(error="нет места на диске"))), "update", "install")
    assert broken["code"] == 1 and "нет места" in broken["message"]
    assert _outside(_update_bus(_updater(Installer(busy=True))), "update", "install")["code"] == 1
    nothing = Installer()
    assert _outside(_update_bus(_updater(nothing, has_update=False)), "update", "install")["data"]["installing"] is False
    assert nothing.started == []


def test_the_program_updates_itself_by_a_command_and_no_page_is_built_for_it() -> None:
    from unittest.mock import Mock

    from main.post_startup_host import PostStartupHost
    from ui import given_commands

    installer = Installer()
    updater = _updater(installer)
    attempts: list[str] = []
    updater.note_auto_install_attempt = attempts.append
    updater.current_update_check_snapshot = lambda: SimpleNamespace(release_history=({"version": "22.9.9.9"},))
    given_commands.use_commands(_update_bus(updater))
    window = SimpleNamespace(isVisible=lambda: False, isMinimized=lambda: False, isActiveWindow=lambda: False)
    host = PostStartupHost(window)
    with (
        patch("updater.ui.quiet_install._card", lambda _window, version: f"card {version}"), patch.object(PostStartupHost, "get_loaded_page", lambda *_a: None),
        patch.object(PostStartupHost, "ensure_page", Mock(side_effect=AssertionError("no page"))),
    ):
        assert host.install_update_quietly("22.9.9.9") is True
        _wait_for(lambda: updater.remembered)
        assert installer.started == [("22.9.9.9", "card 22.9.9.9", True)] and attempts == ["22.9.9.9"] and updater.remembered == [("22.9.9.9", 1)]
        # a person in the window sees the whole update: the page does it
        window.isVisible = window.isActiveWindow = lambda: True
        assert host.install_update_quietly("22.9.9.9") is False
    assert _outside(_update_bus(updater), "update", "install-quietly", "22.9.9.9")["code"] == 2, "only the window gives it"


def test_the_buttons_of_the_update_page_give_the_commands_with_their_own_window() -> None:
    from ui.section_commands import UpdateServiceCommands

    installer = Installer()
    page = UpdateServiceCommands(_update_bus(_updater(installer)), installer, "update install")
    assert page.is_busy is False  # the page reads the service as before
    assert page.start("22.9.9.9", splash="card", start_in_tray=True) is True
    assert installer.started == [("22.9.9.9", "card", True)]
    installer.is_busy = True
    assert page.start("22.9.9.9") is False


def test_the_program_has_one_installation_whoever_begins_it() -> None:
    from app.feature_facades.updater import UpdaterFeature

    feature = UpdaterFeature()
    assert feature.install_service(object()) is feature.install_service(object())
    assert feature.install_service(object()) is not UpdaterFeature().install_service(object())


# ---- the request for help


def test_the_requests_for_help_of_the_pages_and_of_an_agent() -> None:
    from app.feature_facades.blockcheck import BlockcheckFeature
    from app.feature_facades.logs import LogsFeature
    from ui.section_commands import BlockcheckCommands, LogsCommands

    made = SimpleNamespace(archive_paths=["/x/a.zip"], zip_path="/x/a.zip", included_files=["a.log"])
    seen: list = []
    with (
        patch.object(LogsFeature, "prepare_support_bundle", lambda _self, **kw: seen.append(("logs", kw)) or made),
        patch.object(LogsFeature, "get_current_log_file", lambda _self: "now.log"),
        patch.object(BlockcheckFeature, "prepare_support", lambda _self, **kw: seen.append(("check", kw)) or SimpleNamespace(result=made)),
        patch.object(BlockcheckFeature, "prepare_strategy_scan_support", lambda _self, **kw: seen.append(("find", kw)) or made),
    ):
        logs, blockcheck = LogsFeature(), BlockcheckFeature(None, None)
        bus = _bus(logs=logs, blockcheck=blockcheck, orchestra=SimpleNamespace(runner=None))
        worker = LogsCommands(bus, logs).create_support_prepare_worker(1, current_log_file="page.log", orchestra_runner=None)
        assert _heard(worker, "loaded", "failed") == [("loaded", made)]
        page = BlockcheckCommands(bus, blockcheck)
        assert page.prepare_support(run_log_file="r", mode_label="m", extra_domains=[]).result is made
        assert page.prepare_strategy_scan_support(target="x") is made
        assert [name for name, _kw in seen] == ["logs", "check", "find"] and seen[0][1]["current_log_file"] == "page.log"
        answer = _outside(bus, "support", "prepare")
        assert answer["data"]["archives"] == ["/x/a.zip"] and seen[-1] == ("logs", {"current_log_file": "now.log", "orchestra_runner": None})
        assert _outside(bus, "support", "prepare", "--check")["ok"] and seen[-1][0] == "check"


def test_nothing_waits_for_an_answer_that_never_comes() -> None:
    class Silent(Installer):
        def start(self, version, *, splash=None, start_in_tray=False) -> bool:
            self.started.append(version)
            return True

    done = threading.Event()
    box: list = []

    def _job() -> None:
        box.append(_outside(_update_bus(_updater(Silent())), "update", "install", "--timeout", "1"))
        done.set()

    threading.Thread(target=_job, daemon=True).start()
    assert done.wait(5) and box[0]["code"] == 4
