"""E2E: every control of every page is pressed in the real program, and each one gives a command.

Owner 2026-12-26: «проверь, что все кнопки покрыты командами, закрепи это тестами архитектуры проекта, чтобы больше такого не
происходило никогда». A new button without a command fails here by itself: nobody has to remember to write a test for it.
The static half (the window has no other way to do anything) is app.window_checks.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatchcase
from pathlib import Path

import pytest
from test_e2e_cli_program import Program, pytestmark  # noqa: F401  # the same conditions as the other e2e

HERE = Path(__file__).parent
SHARDS = 4
WALK_TIMEOUT_S = 900
# Only in a run from source on Linux: the library of the window asks the system for its theme, and the watchdog of freezes reads the
# stacks through a temporary file (log.live_stack). Neither is an answer to a press.
KNOWN_HANDS = ("subprocess.Popen ('gsettings',) <- ui/look_follow.py", "<- ui/ui_freeze_watchdog.py")


def _press(shard: int) -> dict:
    base = Path(tempfile.mkdtemp(prefix="zg-prs-", dir="/tmp"))
    result, sample = base / "press.json", base / "sample.txt"
    sample.write_text("--filter-tcp=443\n", encoding="utf-8")
    program = None
    try:
        program = Program(base, script=HERE / "press_everything_program.py", extra_env={
            "PAGE_WALK_RESULT": str(base / "walk.json"), "PRESS_RESULT": str(result), "PRESS_SAMPLE": str(sample),
            "PRESS_SHARD": f"{shard}/{SHARDS}", "BROWSER": "true", "PYTHONDONTWRITEBYTECODE": "1",
        })
        deadline = time.monotonic() + WALK_TIMEOUT_S
        while not result.exists():
            assert program.process.poll() is None, "the program died while its controls were pressed"
            assert time.monotonic() < deadline, "the walk did not end"
            time.sleep(0.5)
        time.sleep(0.5)
        return json.loads(result.read_text(encoding="utf-8"))
    finally:
        if program is not None:
            program.close()
        shutil.rmtree(base, ignore_errors=True)


@pytest.fixture(scope="module")
def walks() -> list[dict]:
    with ThreadPoolExecutor(SHARDS) as pool:
        return list(pool.map(_press, range(SHARDS)))


def _view_only() -> list[str]:
    lines = (HERE / "window_view_controls.txt").read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def _needs_a_command(row: dict) -> bool:
    opens = row["effect"].startswith(("page ", "dialog ", "menu", "closes the dialog"))
    return not row["commands"] and not opens


def test_every_control_gives_a_command_or_only_changes_the_look(walks) -> None:
    patterns = _view_only()
    rows = [row for walk in walks for row in walk["controls"]]
    names = {f"{row['page']} | {row['name']}" for row in rows if _needs_a_command(row)}
    # a control that was busy or hidden once and gave its command another time is fine
    names -= {f"{row['page']} | {row['name']}" for row in rows if row["commands"]}
    strange = sorted(name for name in names if not any(fnmatchcase(name, pattern) for pattern in patterns))
    assert strange == [], (
        "these controls give no command (src/cli/commands, given through ui.section_commands or commands.submit). "
        "One that only changes the look of the window goes to tests/window_view_controls.txt with its reason:\n" + "\n".join(strange)
    )


def test_nothing_is_done_past_the_commands(walks) -> None:
    """Files, programs and connections while a control was pressed: the window itself touches none of them."""
    own = sorted({hand for walk in walks for hand in walk["own_hands"] if not any(known in hand for known in KNOWN_HANDS)})
    assert own == [], "\n".join(own)


def test_no_press_breaks_the_window(walks) -> None:
    assert [crash for walk in walks for crash in walk["crashes"]] == []
    assert all(walk.get("finished") for walk in walks)


def test_the_walk_was_a_real_one(walks) -> None:
    """If the walk stops finding the controls, the tests above would pass for nothing."""
    pages = {page for walk in walks for page in walk["pages"]}
    rows = [row for walk in walks for row in walk["controls"]]
    given = {command for row in rows for command in row["commands"]}
    assert len(pages) >= 34
    assert len(rows) >= 380 and sum(bool(row["commands"]) for row in rows) >= 140, (len(rows), sum(bool(row["commands"]) for row in rows))
    assert {"start", "check run", "check find", "dns check", "hosts apply", "look set", "settings set", "telegram start", "update check", "profile off"} <= given


def test_a_button_without_a_command_would_be_noticed() -> None:
    row = {"page": "SERVERS", "name": "button «Новая кнопка»", "commands": [], "effect": "look"}
    assert _needs_a_command(row) and not any(fnmatchcase(f"{row['page']} | {row['name']}", pattern) for pattern in _view_only())
    assert not _needs_a_command({**row, "commands": ["update check"]}) and not _needs_a_command({**row, "effect": "page LOGS"})
