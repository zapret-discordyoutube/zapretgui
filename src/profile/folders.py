from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from folders.defaults import COMMON_FOLDER_KEY, PROFILE_FOLDER_SPLITS, build_default_profile_folders
from folders.state_lock import FOLDERS_SETTINGS_LOCK
from folders.store import FolderLibraryStore, normalize_folder_state
from settings import store as settings_store

from .identity import is_profile_uid
from utils.hidden_errors import hidden_error

# Сериализует read-modify-write состояния папок: воркеры перемещения и
# folder-действия страницы работают из разных потоков.
_PROFILE_FOLDER_STATE_LOCK = FOLDERS_SETTINGS_LOCK


@contextmanager
def profile_folder_state_lock():
    with _PROFILE_FOLDER_STATE_LOCK:
        yield


def load_profile_folder_state() -> dict[str, Any]:
    try:
        folders = settings_store.get_folders_settings()
        raw_state = folders.get("profiles") if isinstance(folders, dict) else None
    except Exception:
        hidden_error()
        raw_state = None
    return normalize_folder_state(raw_state, build_default_profile_folders())


def save_profile_folder_state(state: dict[str, Any]) -> dict[str, Any]:
    with profile_folder_state_lock():
        default_state = build_default_profile_folders()
        next_state = normalize_folder_state(state, default_state)
        folders = settings_store.get_folders_settings()
        current_state = normalize_folder_state(folders.get("profiles"), default_state)
        if current_state == next_state:
            return current_state
        folders["profiles"] = next_state
        return settings_store.set_folders_settings(folders)["profiles"]


def create_profile_folder(name: str) -> str:
    with profile_folder_state_lock():
        state = load_profile_folder_state()
        store = FolderLibraryStore(state, default_state=build_default_profile_folders())
        folder_key = store.create_folder_after(name, COMMON_FOLDER_KEY)
        save_profile_folder_state(store.to_dict())
        return folder_key


def rename_profile_folder(folder_key: str, name: str) -> bool:
    with profile_folder_state_lock():
        state = load_profile_folder_state()
        store = FolderLibraryStore(state, default_state=build_default_profile_folders())
        if not store.rename_folder(folder_key, name):
            return False
        save_profile_folder_state(store.to_dict())
        return True


def delete_profile_folder(folder_key: str) -> bool:
    with profile_folder_state_lock():
        state = load_profile_folder_state()
        store = FolderLibraryStore(state, default_state=build_default_profile_folders())
        if not store.delete_folder(folder_key):
            return False
        save_profile_folder_state(store.to_dict())
        return True


def move_profile_folder_by_step(folder_key: str, direction: int) -> bool:
    with profile_folder_state_lock():
        state = load_profile_folder_state()
        store = FolderLibraryStore(state, default_state=build_default_profile_folders())
        if not store.move_folder_by_step(folder_key, direction):
            return False
        save_profile_folder_state(store.to_dict())
        return True


def set_profile_folder_collapsed(folder_key: str, collapsed: bool) -> bool:
    with profile_folder_state_lock():
        state = load_profile_folder_state()
        store = FolderLibraryStore(state, default_state=build_default_profile_folders())
        if not store.set_folder_collapsed(folder_key, collapsed):
            return False
        save_profile_folder_state(store.to_dict())
        return True


def set_profile_folders_collapsed(collapsed_by_key: dict[str, bool]) -> bool:
    changes = {
        str(folder_key or "").strip(): bool(collapsed)
        for folder_key, collapsed in dict(collapsed_by_key or {}).items()
        if str(folder_key or "").strip()
    }
    if not changes:
        return False
    with profile_folder_state_lock():
        state = load_profile_folder_state()
        store = FolderLibraryStore(state, default_state=build_default_profile_folders())
        changed = False
        for folder_key, collapsed in changes.items():
            changed = bool(store.set_folder_collapsed(folder_key, collapsed)) or changed
        if not changed:
            return False
        save_profile_folder_state(store.to_dict())
        return True


def materialize_profile_folder_items(folder_by_profile_key: dict[str, str]) -> bool:
    """Первичное размещение: закрепляет папку за профилем, у которого ещё нет
    меты. Классификация — правило ПЕРВОГО появления; уже размещённые профили
    не трогаются, дальнейшие изменения текста профиля папку не меняют."""
    assignments = {
        str(profile_key or "").strip(): str(folder_key or "").strip()
        for profile_key, folder_key in dict(folder_by_profile_key or {}).items()
        if str(profile_key or "").strip()
    }
    if not assignments:
        return False
    with profile_folder_state_lock():
        state = load_profile_folder_state()
        folders = state.get("folders", {})
        items = state.setdefault("items", {})
        changed = False
        for profile_key, folder_key in assignments.items():
            if isinstance(items.get(profile_key), dict):
                continue
            target = folder_key if isinstance(folders, dict) and folder_key in folders else COMMON_FOLDER_KEY
            items[profile_key] = {"folder_key": target, "order": None, "rating": 0}
            changed = True
        if not changed:
            return False
        save_profile_folder_state(state)
        return True


def move_untouched_profiles_to_split_folders(folder_by_profile_key: dict[str, str]) -> bool:
    """Переносит профиль в папку, которой не было, когда его размещали.

    Пример: «Голосовые звонки» раньше попадали в Discord, теперь у них своя
    папка. Переезжает только профиль, который пользователь сам не трогал:
    любое ручное перемещение проставляет порядок (`order`) всем профилям
    папки, поэтому `order is None` означает «лежит там, куда положила
    программа». Профиль, возвращённый в старую папку вручную, получает
    порядок и больше не переносится.
    """
    wanted = {
        str(profile_key or "").strip(): str(folder_key or "").strip()
        for profile_key, folder_key in dict(folder_by_profile_key or {}).items()
        if str(folder_key or "").strip() in PROFILE_FOLDER_SPLITS and str(profile_key or "").strip()
    }
    if not wanted:
        return False
    with profile_folder_state_lock():
        state = load_profile_folder_state()
        folders = state.get("folders", {})
        items = state.get("items", {})
        changed = False
        for profile_key, folder_key in wanted.items():
            meta = items.get(profile_key) if isinstance(items, dict) else None
            if not isinstance(meta, dict) or meta.get("order") is not None:
                continue
            if meta.get("folder_key") != PROFILE_FOLDER_SPLITS[folder_key]:
                continue
            if not isinstance(folders, dict) or folder_key not in folders:
                continue
            meta["folder_key"] = folder_key
            changed = True
        if not changed:
            return False
        save_profile_folder_state(state)
        return True


def migrate_profile_item_keys(key_mapping: dict[str, str]) -> bool:
    """Переносит мету папок с legacy-ключей (name:/sig:) на uid-ключи.

    Существующая uid-запись побеждает; legacy-запись в любом случае
    удаляется, чтобы не плодить двойников одного профиля.
    """
    mapping = {
        str(old or "").strip(): str(new or "").strip()
        for old, new in dict(key_mapping or {}).items()
    }
    mapping = {
        old: new
        for old, new in mapping.items()
        if old and new and old != new and not old.startswith("uid:")
    }
    if not mapping:
        return False
    with profile_folder_state_lock():
        state = load_profile_folder_state()
        items = state.get("items")
        if not isinstance(items, dict):
            return False
        changed = False
        for old_key, new_key in mapping.items():
            row = items.pop(old_key, None)
            if row is None:
                continue
            changed = True
            if new_key not in items:
                items[new_key] = row
        if changed:
            save_profile_folder_state(state)
        return changed


def reset_profile_folders(folder_by_profile_key: dict[str, str] | None = None) -> dict[str, Any]:
    """Сброс к начальному правилу: дефолтные папки + первичное размещение всех
    переданных профилей (ключ → папка от классификатора). Детерминирован и
    всегда возвращает свежее состояние — UI обязан перерисоваться."""
    with profile_folder_state_lock():
        state = build_default_profile_folders()
        folders = state["folders"]
        items = state["items"]
        for profile_key, folder_key in dict(folder_by_profile_key or {}).items():
            key = str(profile_key or "").strip()
            if not key:
                continue
            target = str(folder_key or "").strip()
            items[key] = {
                "folder_key": target if target in folders else COMMON_FOLDER_KEY,
                "order": None,
                "rating": 0,
            }
        return save_profile_folder_state(state)


def profile_classification_text(profile) -> str:
    """Текст для правила первичного размещения. Стабильные uid-ключи не несут
    классификационного сигнала и в текст не включаются; контентные ключи
    (шаблоны, legacy) — включаются, в них есть имена hostlist-ов."""
    persistent_key = str(getattr(profile, "persistent_key", "") or "")
    parts: list[str] = [
        str(getattr(profile, "display_name", "") or ""),
        str(getattr(profile, "name", "") or ""),
        "" if is_profile_uid(persistent_key) else persistent_key,
    ]
    try:
        parts.extend(str(line or "") for line in profile.match.all_lines())
    except Exception:
        hidden_error()
    return " ".join(part for part in parts if part)


__all__ = [
    "create_profile_folder",
    "delete_profile_folder",
    "load_profile_folder_state",
    "materialize_profile_folder_items",
    "move_untouched_profiles_to_split_folders",
    "profile_classification_text",
    "move_profile_folder_by_step",
    "profile_folder_state_lock",
    "rename_profile_folder",
    "reset_profile_folders",
    "save_profile_folder_state",
    "set_profile_folder_collapsed",
    "set_profile_folders_collapsed",
]
