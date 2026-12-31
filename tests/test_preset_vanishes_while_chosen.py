"""Автозапуск и замена копии встроенного пресета идут одновременно: копия исчезает между выбором пути и проверкой файла."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.paths import AppPaths
from presets import mode_coordinator
from presets.file_store import PresetFileStore
from presets.mode_coordinator import PresetModeCoordinator, PresetModeError
from presets.selection_service import PresetSelectionService
from settings.mode import ENGINE_WINWS2, ZAPRET2_MODE

NAME = "general ALT11 1.10.3 (game filter).txt"
TEXT = "# Preset: general ALT11 1.10.3 (game filter)\n# BuiltinVersion: {}\n--wf-tcp-out=443\n"


@pytest.fixture
def world(tmp_path, monkeypatch):
    paths = AppPaths(user_root=tmp_path, local_root=tmp_path)
    folders = paths.engine_paths(ENGINE_WINWS2).ensure_directories()
    (folders.builtin_presets_dir / NAME).write_text(TEXT.format("2.45"), encoding="utf-8")
    (folders.user_presets_dir / NAME).write_text(TEXT.format("2.44"), encoding="utf-8")
    store = PresetFileStore(paths)
    selection = PresetSelectionService(store)
    monkeypatch.setattr(
        selection, "ensure_selected_manifest", lambda engine, preferred_file_name="": store.get_manifest(engine, NAME)
    )
    monkeypatch.setattr(mode_coordinator.time, "sleep", lambda _s: None)
    return PresetModeCoordinator(paths, selection, store), store, folders


def test_the_builtin_preset_is_taken_when_the_copy_vanishes(world, monkeypatch) -> None:
    coordinator, store, folders = world
    real = store.get_source_path
    asked: list[Path] = []

    def path_then_replaced(engine, file_name):
        path = real(engine, file_name)
        asked.append(path)
        if len(asked) == 1:
            store.delete_preset(engine, file_name)  # соседний поток заменил копию встроенным пресетом
        return path

    monkeypatch.setattr(store, "get_source_path", path_then_replaced)

    snapshot = coordinator.get_startup_snapshot(ZAPRET2_MODE)

    assert asked[0] == folders.user_presets_dir / NAME
    assert snapshot.preset_path == folders.builtin_presets_dir / NAME
    assert snapshot.preset_file_name == NAME


def test_a_file_that_never_appears_is_still_an_error(world, monkeypatch) -> None:
    coordinator, store, folders = world
    asked: list[int] = []

    def gone(_engine, _file_name):
        asked.append(1)
        return folders.user_presets_dir / "нет такого.txt"

    monkeypatch.setattr(store, "get_source_path", gone)

    with pytest.raises(PresetModeError, match="not found"):
        coordinator.get_startup_snapshot(ZAPRET2_MODE)
    assert len(asked) == len(mode_coordinator._CHOOSE_AGAIN_PAUSES_S) + 1


@pytest.mark.parametrize("comes_back", [True, False])
def test_a_file_that_is_being_renamed_brings_no_spare_preset(tmp_path, monkeypatch, comes_back) -> None:
    """22.0.1.152: переименование выбранного пресета на миг увело обход на «Default v1» и обратно."""
    from presets import selection_service

    paths = AppPaths(user_root=tmp_path, local_root=tmp_path)
    folders = paths.engine_paths(ENGINE_WINWS2).ensure_directories()
    (folders.builtin_presets_dir / "Default v1.txt").write_text("# Preset: Default v1\n--wf-tcp-out=443\n", encoding="utf-8")
    mine = folders.user_presets_dir / "Мой пресет.txt"
    monkeypatch.setattr("settings.store.get_selected_source_preset_file_name", lambda _engine: mine.name)
    pauses: list[float] = []

    def pause(seconds):
        pauses.append(seconds)
        if comes_back:
            mine.write_text("# Preset: Мой пресет\n--wf-tcp-out=443\n", encoding="utf-8")

    monkeypatch.setattr(selection_service.time, "sleep", pause)
    selection = PresetSelectionService(PresetFileStore(paths))
    events: list[str] = []
    selection.add_listener(lambda _engine, _name, reason, _detail: events.append(reason))

    chosen = selection.ensure_selected_manifest(ENGINE_WINWS2)
    assert chosen.file_name == (mine.name if comes_back else "Default v1.txt")
    assert events == ([] if comes_back else ["fallback"])
    waited = len(pauses)
    selection.ensure_selected_manifest(ENGINE_WINWS2)
    assert len(pauses) == waited, "об одном и том же пропавшем файле ждут один раз"
