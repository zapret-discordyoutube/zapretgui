"""The launch writes two files in a row (for the engine and for the dry run); clearing the folder must keep both."""

from __future__ import annotations

import os
import time

import pytest

from winws_runtime.runners.preset_runner_support import AT_CONFIG_MAX_FILES, prune_at_config_cache


@pytest.mark.parametrize("shift", (-400 * 86400, 0), ids=("clock set back", "old preset chosen again"))
def test_the_engine_file_survives_the_dry_run_file(tmp_path, shift):
    # auto reports of 22.0.1.130: «could not load config file» for two people, both with a wrong date
    now = time.time()
    for i in range(AT_CONFIG_MAX_FILES):
        path = tmp_path / f"winws2_at_old{i}.txt"
        path.write_text("x")
        os.utime(path, (now - i, now - i))

    def used(name, stamp):
        path = tmp_path / name
        path.write_text("x")
        os.utime(path, (stamp, stamp))
        prune_at_config_cache(str(tmp_path), str(path), filename_prefix="winws2_at_")
        return path

    engine = used("winws2_at_engine.txt", now + shift - 100)
    dry_run = used("winws2_at_dry.txt", now + shift)
    assert dry_run.exists() and engine.exists()
    assert len(list(tmp_path.iterdir())) == AT_CONFIG_MAX_FILES
