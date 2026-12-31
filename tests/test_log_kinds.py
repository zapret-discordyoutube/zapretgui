"""Журнал winws под нынешним именем находят все: обращение, страница журналов, очистка."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from log import log_kinds


class WinwsDebugLogTests(unittest.TestCase):
    def test_pattern_matches_the_name_the_preset_writes(self) -> None:
        import fnmatch

        from profile.settings import _build_stable_debug_log_file

        name = Path(_build_stable_debug_log_file("Default")).name
        self.assertTrue(any(fnmatch.fnmatch(name, pattern) for pattern in log_kinds.WINWS_DEBUG_LOG_PATTERNS), name)

    def test_blockcheck_support_takes_the_winws_log(self) -> None:
        import support_request_actions as actions
        from support_request_bundle import find_recent_logs

        with tempfile.TemporaryDirectory() as folder:
            for order, name in enumerate(("Default_debug.log", "blockcheck_run_1_full.json")):
                path = Path(folder) / name
                path.write_text("x", encoding="utf-8")
                os.utime(path, (1000 + order, 1000 + order))
            found = find_recent_logs(logs_folder=folder, patterns=actions.BLOCKCHECK_RECENT_PATTERNS, limit_per_pattern=2)
        self.assertIn("Default_debug.log", [path.name for path in found])

    def test_logs_page_counts_the_winws_log(self) -> None:
        from log import commands

        with tempfile.TemporaryDirectory() as folder:
            for name in ("Default_debug.log", "zapret_winws2_debug_20260101.log", "zapret_log_1.txt"):
                (Path(folder) / name).write_text("x", encoding="utf-8")
            with patch.object(commands, "LOGS_FOLDER", folder):
                stats = commands.build_stats()
        self.assertEqual((stats.debug_logs, stats.app_logs), (2, 1))


if __name__ == "__main__":
    unittest.main()


def test_debug_journals_of_the_orchestrator_are_cleaned_and_bounded(tmp_path, monkeypatch):
    """Owner's PC 2026-12-31: 1.4 GB of winws2_debug_*.log from two weeks before, the cleanup did not know the name."""
    import os

    from log import log as log_module

    monkeypatch.setattr(log_module, "MAX_DEBUG_LOG_BYTES", 250)
    for number in range(6):
        path = tmp_path / f"winws2_debug_2026121{number}_000000.log"
        path.write_bytes(b"x" * 100)
        os.utime(path, (1000 + number, 1000 + number))
    (tmp_path / "Default_v1_debug.log").write_bytes(b"x" * 900)
    os.utime(tmp_path / "Default_v1_debug.log", (10, 10))
    (tmp_path / "orchestra_20261217_000000.log").write_bytes(b"x" * 900)
    log_module.cleanup_old_logs(str(tmp_path))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["orchestra_20261217_000000.log", "winws2_debug_20261214_000000.log", "winws2_debug_20261215_000000.log"]


def test_the_newest_debug_journal_stays_whatever_its_size(tmp_path, monkeypatch):
    from log import log as log_module

    monkeypatch.setattr(log_module, "MAX_DEBUG_LOG_BYTES", 10)
    (tmp_path / "winws2_debug_20261231_000000.log").write_bytes(b"x" * 100)
    log_module.cleanup_old_logs(str(tmp_path))
    assert len(list(tmp_path.iterdir())) == 1


def test_a_debug_journal_written_just_now_is_left_alone(tmp_path, monkeypatch):
    from log import log as log_module

    monkeypatch.setattr(log_module, "MAX_DEBUG_LOG_BYTES", 10)
    for name in ("winws2_debug_20261231_000000.log", "Default_v1_debug.log"):
        (tmp_path / name).write_bytes(b"x" * 100)
    log_module.cleanup_old_logs(str(tmp_path))
    assert len(list(tmp_path.iterdir())) == 2
