"""E2E: the real program opens every page of its window, and no page writes an error or breaks.

22.0.1.105: the page of the profile order did not open for anybody. The module loaded, the tests of the page used a prepared
feature, so nothing saw it before the reports of people did.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path

from test_e2e_cli_program import Program, pytestmark  # noqa: F401  # the same conditions as the other e2e

WALK_TIMEOUT_S = 150
NO_ENGINE_HERE = "Служба обхода Zapret не запущена"  # the test machine has no engine service


def test_every_page_of_the_window_opens_without_an_error() -> None:
    base = Path(tempfile.mkdtemp(prefix="zg-page-", dir="/tmp"))
    result = base / "walk.json"
    program = None
    try:
        program = Program(base, script=Path(__file__).with_name("page_walk_program.py"), extra_env={"PAGE_WALK_RESULT": str(result)})
        deadline = time.monotonic() + WALK_TIMEOUT_S
        while not result.exists():
            assert program.process.poll() is None, "the program died on the way"
            assert time.monotonic() < deadline, "the walk did not end"
            time.sleep(0.5)
        time.sleep(0.5)
        walk = json.loads(result.read_text(encoding="utf-8"))
        journal = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in (program.root / "user" / "logs").glob("zapret_log_*.txt"))
    finally:
        if program is not None:
            program.close()
        shutil.rmtree(base, ignore_errors=True)
    assert walk["crashes"] == [] and walk["finished"] is True
    assert walk["refused"] == {}
    assert len(walk["shown"]["zapret2_mode"]) >= 24
    errors = [line for line in journal.splitlines() if ("ERROR" in line or "CRITICAL" in line) and NO_ENGINE_HERE not in line]
    assert errors == []
