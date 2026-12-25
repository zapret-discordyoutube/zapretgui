"""core <- cli <- window: the guard notices each wrong direction and never lets a debt grow."""

from __future__ import annotations

import pytest

from app import architecture_checks as checks


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(checks, "CORE_UI_IMPORTS_LIST", tmp_path / "core.txt")
    monkeypatch.setattr(checks, "WINDOW_CORE_CALLS_LIST", tmp_path / "window.txt")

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


@pytest.mark.parametrize("line", ("self._dns_feature.apply()", "x = presets_feature.save_all", "from dns.commands import apply", "from hosts import public"))
def test_the_window_may_not_reach_the_core_past_the_commands(tree, line) -> None:
    assert checks.check_window_gives_commands([tree("src/dns/ui/page.py", line + "\n")])


def test_giving_a_command_is_fine(tree) -> None:
    text = 'from cli.bus import CommandBus\nself._commands.submit("start")\n'
    assert not checks.check_window_gives_commands([tree("src/dns/ui/page.py", text)])


def test_a_list_allows_the_old_lines_but_no_new_ones_and_must_follow_down(tree) -> None:
    checks.WINDOW_CORE_CALLS_LIST.write_text("src/dns/ui/page.py 1\n", encoding="utf-8")
    assert not checks.check_window_gives_commands([tree("src/dns/ui/page.py", "a_feature.x\n")])
    assert checks.check_window_gives_commands([tree("src/dns/ui/page.py", "a_feature.x\na_feature.y\n")])
    assert checks.check_window_gives_commands([tree("src/dns/ui/page.py", "\n")])


def test_an_action_that_became_a_command_has_no_excuse(tree) -> None:
    checks.WINDOW_CORE_CALLS_LIST.write_text("src/profile/ui/page.py 1\n", encoding="utf-8")
    assert checks.check_window_gives_commands([tree("src/profile/ui/page.py", "profile_feature.delete_profile(m, k)\n")])


def test_the_real_tree_keeps_the_layers() -> None:
    files = checks._python_files()
    assert [problem.format() for problem in (*checks.check_layers(files), *checks.check_window_gives_commands(files))] == []
