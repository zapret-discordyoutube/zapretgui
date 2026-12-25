"""core <- cli <- window: the guard notices each wrong direction."""

from __future__ import annotations

import pytest

from app import architecture_checks as checks


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(checks, "SRC_ROOT", tmp_path / "src")
    monkeypatch.setattr(checks, "WINDOW_CORE_READS_LIST", tmp_path / "reads.txt")
    (tmp_path / "reads.txt").write_text("# data only\ndns.plans: TITLE\n", encoding="utf-8")
    (tmp_path / "src" / "dns").mkdir(parents=True)
    (tmp_path / "src" / "startup").mkdir()

    def _add(rel: str, text: str):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    return _add


@pytest.mark.parametrize("line", ("from ui.theme import x", "from dns.ui.page import x", "from PyQt6.QtWidgets import QWidget", "    import qfluentwidgets"))
def test_the_core_may_not_import_the_window(tree, line) -> None:
    assert checks.check_layers([tree("src/dns/service.py", line + "\n")])
    assert not checks.check_layers([tree("src/dns/ui/page.py", line + "\n")])


def test_the_core_may_not_import_the_commands_and_the_commands_not_the_window(tree) -> None:
    assert checks.check_layers([tree("src/dns/service.py", "from cli.bus import CommandBus\n")])
    assert checks.check_layers([tree("src/cli/commands/dns.py", "from ui.theme import x\n")])
    assert not checks.check_layers([tree("src/cli/commands/log.py", "from log.log import LOG_FILE\n")])
    assert not checks.check_layers([tree("src/client/a.py", "from client import b\n")])


@pytest.mark.parametrize("line", (
    "from dns.commands import apply", "from dns import public", "import dns.service", "from ..service import apply", "from dns.plans import TITLE, save",
    "from startup.kaspersky import disable_kaspersky_warning_forever", "self._runtime_feature.close_foreign_winws(pids)", "control.exit_program()",
))
def test_the_window_may_not_reach_the_core_past_the_commands(tree, line) -> None:
    assert checks.check_window_gives_commands([tree("src/dns/ui/page.py", line + "\n")])


def test_reading_is_allowed_by_name(tree) -> None:
    assert not checks.check_window_gives_commands([tree("src/dns/ui/page.py", "from dns.plans import TITLE\nself._dns_feature.list_servers()\n")])


def test_the_buttons_in_the_assembly_give_commands_too(tree) -> None:
    line = "start=lambda: features.runtime.start(skip_conflict_prompt=True)\n"
    assert checks.check_window_gives_commands([tree("src/main/window_notifications_setup.py", line)])
    assert not checks.check_window_gives_commands([tree("src/main/post_startup.py", line)])


def test_a_name_nobody_reads_any_more_leaves_the_list(tree) -> None:
    page = tree("src/dns/ui/page.py", "from dns.plans import TITLE\n")
    assert not checks.check_window_core_reads_list([page])
    assert checks.check_window_core_reads_list([tree("src/dns/ui/page.py", "\n")])


def test_giving_a_command_is_fine(tree) -> None:
    text = 'from cli.bus import CommandBus\nself._commands.submit("start")\n'
    assert not checks.check_window_gives_commands([tree("src/dns/ui/page.py", text)])


def test_an_action_that_became_a_command_has_no_excuse(tree) -> None:
    assert checks.check_window_gives_commands([tree("src/profile/ui/page.py", "profile_feature.delete_profile(m, k)\n")])


def test_a_new_name_of_a_feature_must_be_sorted_out(monkeypatch) -> None:
    from ui import core_reads

    monkeypatch.setitem(core_reads.READS, "logs", core_reads.READS["logs"] - {"list_logs"})
    assert any("LogsFeature.list_logs" in problem.message for problem in checks.check_core_reads())


def test_an_adapter_refuses_what_belongs_to_the_program() -> None:
    from types import SimpleNamespace

    from ui.section_commands import RuntimeCommands

    seen = RuntimeCommands(None, SimpleNamespace(is_running=lambda: True, start=lambda: True))
    assert seen.is_running()
    with pytest.raises(AttributeError, match="дайте команду"):
        seen.start  # noqa: B018 - the access itself is refused


def test_the_real_tree_keeps_the_layers() -> None:
    files = checks._python_files()
    assert [problem.format() for problem in (
        *checks.check_layers(files), *checks.check_window_gives_commands(files), *checks.check_window_core_reads_list(files), *checks.check_core_reads(),
    )] == []
