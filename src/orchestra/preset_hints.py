"""Strategies of the user's own presets for the orchestrator (owner 2026-12-19).

The preset «ALL TCP & UDP hostfakesplit_multi_syndata» opened pic.cdnx365.com on the owner's PC while the orchestrator
tried 15 strategies there in three minutes and never that one. What the user's presets use is known to open sites on
this network: the engine gets these strategy ids (prefer=@file) and, on a site where two or more strategies already
failed, tries them before the others not tried there yet.

Sources: the preset selected in the Zapret 2 mode (built-in or own) and the user's own presets.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping

MAX_PRESETS = 60


def strategy_ids(preset_texts: Iterable[tuple[str, str]], catalogs: Mapping[str, Mapping]) -> list[str]:
    """Catalog ids of the strategies in these presets, first seen first (only profiles that are on)."""
    from profile.derived_cache import catalog_name_for_profile
    from profile.parser import parse_preset_text
    from profile.strategy_usage import _CatalogIndex

    ids: list[str] = []
    indexes: dict[str, _CatalogIndex] = {}
    for name, text in preset_texts:
        try:
            preset = parse_preset_text(text, engine="winws2", source_name=name)
        except Exception:
            continue
        for profile in preset.profiles:
            if not getattr(profile, "enabled", True):
                continue
            catalog = catalog_name_for_profile(profile)
            if not catalog or catalog not in catalogs:
                continue
            index = indexes.get(catalog)
            if index is None:
                index = indexes[catalog] = _CatalogIndex("winws2", catalogs.get(catalog, {}))
            strategy_id = index.strategy_id(getattr(profile.strategy, "strategy_lines", ()) or ())
            if strategy_id and strategy_id not in ids:
                ids.append(strategy_id)
    return ids


def user_preset_texts(user_presets_dir: Path, builtin_presets_dir: Path, selected: str | None) -> list[tuple[str, str]]:
    """The selected preset first (own or built-in), then the user's own presets."""
    files: list[Path] = []
    if selected:
        for folder in (user_presets_dir, builtin_presets_dir):
            candidate = Path(folder) / selected
            if candidate.is_file():
                files.append(candidate)
                break
    try:
        own = sorted(Path(user_presets_dir).glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        own = []
    for path in own:
        if path not in files:
            files.append(path)
    texts = []
    for path in files[:MAX_PRESETS]:
        try:
            texts.append((path.name, path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return texts
