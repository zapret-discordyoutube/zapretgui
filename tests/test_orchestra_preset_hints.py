"""Strategies of the user's own presets go to the orchestrator (orchestra.preset_hints, owner 2026-12-19)."""

from __future__ import annotations

from pathlib import Path

from core.paths import AppPaths
from orchestra.preset_hints import strategy_ids, user_preset_texts
from profile.strategy_catalog import load_strategy_catalogs

BUILTIN = Path("src/presets/builtin/winws2")
PRESET = "ALL TCP & UDP hostfakesplit_multi_syndata.txt"


def test_the_preset_that_opened_the_site_gives_its_strategy():
    catalogs = load_strategy_catalogs(AppPaths(user_root=Path("src").resolve(), local_root=Path("src").resolve()), "winws2")
    text = (BUILTIN / PRESET).read_text(encoding="utf-8")
    ids = strategy_ids([(PRESET, text)], catalogs)
    assert "hostfakesplit_multi_syndata" in ids
    assert len(ids) == len(set(ids))
    assert strategy_ids([("broken.txt", "not a preset")], catalogs) == []


def test_selected_preset_first_then_own_ones(tmp_path):
    own, builtin = tmp_path / "winws2", tmp_path / "winws2_builtin"
    own.mkdir()
    builtin.mkdir()
    (builtin / "Chosen.txt").write_text("chosen", encoding="utf-8")
    (own / "Mine.txt").write_text("mine", encoding="utf-8")
    texts = user_preset_texts(own, builtin, "Chosen.txt")
    assert [name for name, _ in texts] == ["Chosen.txt", "Mine.txt"]
    assert [name for name, _ in user_preset_texts(own, builtin, None)] == ["Mine.txt"]
    assert [name for name, _ in user_preset_texts(own, builtin, "Gone.txt")] == ["Mine.txt"]
