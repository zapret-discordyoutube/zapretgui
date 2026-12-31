from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any
import threading
import time

from folders.defaults import classify_profile_folder
from log.log import log
from presets.cache_signatures import path_cache_signature
from settings.mode import DEFAULT_LAUNCH_METHOD, ENGINE_WINWS2, PRESET_LAUNCH_METHODS, engine_for_launch_method, normalize_launch_method
from settings.store import (
    get_profile_identity_registry,
    get_user_profiles_revision,
    set_profile_identity_registry,
)
from app.performance_metrics import log_ui_timing_since

from .derived_cache import (
    PresetSourcesCache,
    ProfileDerivedCache,
    catalog_name_for_profile,
    profile_raw_text,
    profile_strategy_shape,
    strategy_identity_lines,
)
from .folders import (
    load_profile_folder_state,
    materialize_profile_folder_items,
    move_untouched_profiles_to_split_folders,
    profile_classification_text,
    profile_folder_state_lock,
    save_profile_folder_state,
)
from .identity import is_profile_uid, normalize_identity_registry, resolve_profile_identities
from .list_interpreter import build_profile_list_sources
from .ordering import live_items_from_sources, plan_profile_move, resolve_profile_order_view
from .key_resolution import (
    PresetProfileMoveResult,
    build_preset_profile_key_map,
    find_profile_list_source,
    resolve_preset_profile_reference_index,
    resolve_preset_profile_row_index,
)
from lists.core.hostlist_syntax import HostlistIndex
from .list_file_editor import (
    count_profile_list_entries,
    profile_list_file_reference,
    read_profile_list_file_text_parts,
    validate_profile_list_file_text,
    write_profile_list_file_text,
)
from .filter_switch import (
    filter_kind_switch_creates_preset_duplicate,
    filter_kinds_without_preset_duplicates,
    resolve_filter_kind_switch,
)
from .models import EngineName, Preset, Profile, build_profile_logical_key
from .parser import parse_preset_text
from .serializer import (
    append_profile_from_template,
    serialize_preset,
    with_profile_deleted,
    with_profile_duplicated,
    with_profile_enabled,
    with_profile_moved,
    with_profile_raw_text,
    with_profile_ready_strategy,
    with_profile_user_match,
)
from .strategy_state import ProfileStrategyState, ProfileStrategyStateStore
from .strategy_catalog import StrategyEntry, load_strategy_catalogs_with_signature
from .icons import ProfileIconSpec, resolve_profile_icon
from .strategy_usage import StrategyPlace, load_builtin_strategy_usage, service_key
from .strategy_shape import composite_identity, strategy_shape
from .state import (
    ProfileListFileEditorState,
    ProfileListItem,
    ProfileListPayload,
    ProfileSetupPayload,
    StrategyApplyResult,
)
from .template_library import load_profile_template_library
from .user_profiles import create_user_profile, delete_user_profile, update_user_profile
from .editable_settings import (
    EditableProfileSettings,
    filter_value_is_file_reference,
    new_profile_insert_index,
    normalize_filter_value,
    read_editable_profile_settings,
    with_editable_profile,
    with_editable_profile_settings,
)
from utils.hidden_errors import hidden_error


PROFILE_LIST_PAYLOAD_CACHE_LIMIT = 24


@dataclass(slots=True)
class _SelectedPresetSnapshot:
    revision: tuple[object, ...]
    preset: Preset
    manifest: object


# Поля размещения строки в списке (папка, порядок): их знает только полная
# сборка списка с мета-данными папок. Элемент, пересобранный после смены
# стратегии, строится без них — берём из строки, которую он заменяет.
_LIST_PLACEMENT_FIELDS = ("group", "group_name", "order", "group_rank", "group_collapsed")


def _with_list_placement_of(item: ProfileListItem, current: ProfileListItem) -> ProfileListItem:
    try:
        return replace(item, **{field: getattr(current, field) for field in _LIST_PLACEMENT_FIELDS})
    except Exception:
        hidden_error()
        return item


def _identity_entry(profile: Profile) -> dict[str, str]:
    """Запись реестра идентичности — как в _update_identity_registry_for_edit."""
    return {
        "name": str(profile.name or "").strip(),
        "sig": str(build_profile_logical_key(profile.match_signature) or "").strip(),
    }


class ProfilePresetService:
    def __init__(self, profile_services, launch_method: str = DEFAULT_LAUNCH_METHOD) -> None:
        self._profile_services = profile_services
        self._presets = profile_services._presets_feature
        self._app_paths = profile_services._app_paths
        self._launch_method = normalize_launch_method(launch_method)
        self._engine = _engine_for_method(self._launch_method)
        self._state_store = ProfileStrategyStateStore()
        self._selected_preset_snapshot: _SelectedPresetSnapshot | None = None
        self._profile_list_snapshot: ProfileListPayload | None = None
        self._profile_list_snapshot_revision: tuple[object, ...] | None = None
        self._profile_list_snapshots_by_revision: OrderedDict[
            tuple[object, ...],
            ProfileListPayload,
        ] = OrderedDict()
        self._profile_derived_cache = ProfileDerivedCache()
        self._profile_sources_cache = PresetSourcesCache()
        self._profile_list_lock = threading.RLock()

    @property
    def engine(self) -> EngineName:
        return self._engine

    def load_selected_preset(self) -> tuple[Preset, object]:
        revision, manifest, source_text = self._selected_preset_revision()
        return self._load_selected_preset_for_revision(revision, manifest, source_text)

    def _load_selected_preset_for_revision(
        self,
        revision: tuple[object, ...],
        manifest: object,
        source_text: str | None,
    ) -> tuple[Preset, object]:
        snapshot = self._selected_preset_snapshot
        if snapshot is not None and snapshot.revision == revision:
            return snapshot.preset, snapshot.manifest

        read_started_at = time.perf_counter()
        if source_text is None:
            source_text, manifest = self._presets.read_selected_preset_source(self._launch_method)
        self._log_timing("profile_feature.selected_preset.read", read_started_at)

        parse_started_at = time.perf_counter()
        preset = parse_preset_text(source_text, engine=self._engine, source_name=manifest.file_name)
        self._log_timing("profile_feature.selected_preset.parse", parse_started_at)

        identity_started_at = time.perf_counter()
        self._restamp_profile_identities(preset)
        self._log_timing("profile_feature.selected_preset.identity", identity_started_at)

        snapshot = _SelectedPresetSnapshot(
            revision=revision,
            preset=preset,
            manifest=manifest,
        )
        self._selected_preset_snapshot = snapshot
        return snapshot.preset, snapshot.manifest

    def _restamp_profile_identities(self, preset: Preset) -> None:
        """persistent_key = стабильный uid из sidecar-реестра идентичности.

        Реестр (`profile_identity.<engine>` в settings) — единственное место,
        где контент профиля участвует в идентичности: resolver сопоставляет
        профили парса последним известным (имя, сигнатура) и выдаёт прежний
        uid при переименовании или правке match-строк. Впервые увиденные
        профили получают новый uid и один раз материализуются в папку
        классификатором (правило первичного размещения).

        Кэш снапшота по revision гарантирует один resolve на изменение файла.
        При сбое settings-хранилища остаёмся на контентных ключах парсера —
        деградация до старого поведения, а не отказ загрузки."""
        try:
            registry = get_profile_identity_registry(self._engine)
            entries = [
                (profile.name, build_profile_logical_key(profile.match_signature))
                for profile in preset.profiles
            ]
            resolution = resolve_profile_identities(entries, registry)
            legacy_key_mapping: dict[str, str] = {}
            for profile, uid in zip(preset.profiles, resolution.uids):
                legacy_key = str(profile.persistent_key or "").strip()
                if legacy_key and not legacy_key.startswith("uid:") and legacy_key != uid:
                    legacy_key_mapping[legacy_key] = uid
                profile.persistent_key = uid
            if resolution.registry != normalize_identity_registry(registry):
                set_profile_identity_registry(self._engine, resolution.registry)
            if legacy_key_mapping:
                # Мета, сохранённая до появления uid, ключевалась контентными
                # ключами парсера (name:/sig:) — переносим её на uid, чтобы
                # переименование профиля больше ничего не теряло.
                from profile.folders import migrate_profile_item_keys

                migrate_profile_item_keys(legacy_key_mapping)
                self._state_store.migrate_profile_keys(legacy_key_mapping)
            folder_by_uid = {
                uid: classify_profile_folder(profile_classification_text(profile))
                for profile, uid in zip(preset.profiles, resolution.uids)
            }
            if resolution.new_uids:
                materialize_profile_folder_items(
                    {uid: folder for uid, folder in folder_by_uid.items() if uid in resolution.new_uids}
                )
            # Уже размещённые профили: переезд в папку, появившуюся позже
            # (звонки вынесены из Discord), если пользователь их не трогал.
            move_untouched_profiles_to_split_folders(folder_by_uid)
        except Exception as exc:
            log(f"ProfilePresetService: не удалось применить реестр идентичности профилей: {exc}", "ERROR")

    def save_selected_preset(
        self,
        preset: Preset,
        *,
        content_change_kind: str = "",
        changed_profile_key: str = "",
    ) -> None:
        source_text = serialize_preset(preset)
        snapshot = self._selected_preset_snapshot
        if (
            snapshot is not None
            and serialize_preset(snapshot.preset) == source_text
            and self._snapshot_matches_disk(snapshot)
        ):
            return
        self._save_selected_preset_source(source_text, content_change_kind=content_change_kind)
        if str(content_change_kind or "").strip() == "strategy_only" and str(changed_profile_key or "").strip():
            self._refresh_strategy_only_snapshots(str(changed_profile_key or "").strip())
            return
        self._invalidate_selected_preset_snapshot()

    def _commit_preset(
        self,
        preset: Preset,
        *,
        content_change_kind: str = "",
        changed_profile_key: str = "",
        expect=None,
    ) -> str:
        """Записать пресет и подтвердить результат чтением файла.

        Единственная точка записи мутаций профиля. `expect` получает
        перечитанный пресет и возвращает причину расхождения ("" — совпало):
        без такой проверки «успех» означал бы лишь «мы попросили записать»,
        и любой молчаливый no-op оставлял UI в состоянии, которого нет на диске.
        """
        self.save_selected_preset(
            preset,
            content_change_kind=content_change_kind,
            changed_profile_key=changed_profile_key,
        )
        if expect is None:
            return ""
        try:
            stored = self._read_stored_preset()
        except Exception as exc:
            log(f"ProfilePresetService: не удалось перечитать пресет после записи: {exc}", "ERROR")
            return f"reload_failed_after_write: {exc}"
        reason = str(expect(stored) or "").strip()
        if reason:
            log(f"ProfilePresetService: запись пресета не подтверждена: {reason}", "ERROR")
        return reason

    def _commit_preset_or_raise(self, preset: Preset, *, expect) -> None:
        """Записать пресет; неподтверждённая запись — исключение, а не «успех».

        Раньше такие правки возвращали None, как «profile не найден», и окно
        показывало новое состояние, которого на диске нет.
        """
        failure = self._commit_preset(preset, expect=expect)
        if failure:
            raise RuntimeError(f"Пресет не сохранён: {failure}")

    def edit_selected_preset(self, edit, *, content_change_kind: str = "preset_structure") -> tuple[str, Any]:
        """Правка выбранного пресета внешней фичей через общий путь записи.

        `edit(preset)` получает текущий пресет (его нельзя менять на месте) и
        возвращает `(новый_пресет, результат, expect)`. Запись идёт через
        `_commit_preset`: проверка перечитыванием файла и сброс снапшотов —
        как у правок со страницы profile-ов. Неподтверждённая запись —
        исключение, а не молчаливый «успех».
        """
        preset, manifest = self.load_selected_preset()
        updated, result, expect = edit(preset)
        failure = self._commit_preset(updated, content_change_kind=content_change_kind, expect=expect)
        if failure:
            raise RuntimeError(f"Пресет не сохранён: {failure}")
        return str(getattr(manifest, "file_name", "") or ""), result

    def _read_stored_preset(self) -> Preset:
        """Пресет прямо из файла, без кэшей и перештамповки идентичностей.

        Верификация записи обязана смотреть на диск, но не должна двигать
        реестр идентичности: его обновляет вызывающая мутация.
        """
        source_text, manifest = self._presets.read_selected_preset_source(self._launch_method)
        return parse_preset_text(
            source_text,
            engine=self._engine,
            source_name=str(getattr(manifest, "file_name", "") or ""),
        )

    def _snapshot_matches_disk(self, snapshot: _SelectedPresetSnapshot) -> bool:
        """Отражает ли снапшот в памяти текущее содержимое файла.

        Пропуск записи опирается на сравнение с этим снапшотом, поэтому его
        расхождение с диском (внешняя правка файла, неудачная предыдущая
        запись) превращало «нечего писать» в молчаливую потерю изменений.
        """
        try:
            revision, _manifest, _source_text = self._selected_preset_revision()
        except Exception as exc:
            log(f"profile_feature.save_selected_preset.revision_check_failed: {exc}", "DEBUG")
            return False
        return snapshot.revision == revision

    def _save_selected_preset_source(self, source_text: str, *, content_change_kind: str = "") -> None:
        save = self._presets.save_selected_preset_source
        clean_kind = str(content_change_kind or "").strip()
        if clean_kind:
            try:
                save(self._launch_method, source_text, content_change_kind=clean_kind)
                return
            except TypeError as exc:
                if "content_change_kind" not in str(exc):
                    raise
        save(self._launch_method, source_text)

    def list_profiles(self) -> ProfileListPayload:
        with self._profile_list_lock:
            return self._list_profiles_locked()

    def get_cached_profile_list(self) -> ProfileListPayload | None:
        entry = self.get_cached_profile_list_entry()
        if entry is None:
            return None
        _revision, payload = entry
        return payload

    def get_cached_profile_list_entry(self) -> tuple[tuple[object, ...], ProfileListPayload] | None:
        lock_acquired = self._profile_list_lock.acquire(blocking=False)
        if not lock_acquired:
            return None
        try:
            snapshot = self._profile_list_snapshot
            if snapshot is None and not self._profile_list_snapshots_by_revision:
                return None
            try:
                list_revision = self._current_profile_list_revision()
            except Exception as exc:
                log(f"profile_feature.list_profiles.cache_check_failed: {exc}", "DEBUG")
                return None
            revision_snapshot = self._profile_list_snapshots_by_revision.get(list_revision)
            if revision_snapshot is not None:
                self._profile_list_snapshots_by_revision.move_to_end(list_revision)
                self._profile_list_snapshot = revision_snapshot
                self._profile_list_snapshot_revision = list_revision
                return list_revision, revision_snapshot
            if snapshot is None or self._profile_list_snapshot_revision is None:
                return None
            if self._profile_list_snapshot_revision != list_revision:
                return None
            return list_revision, snapshot
        finally:
            self._profile_list_lock.release()

    def peek_cached_profile_list(self) -> ProfileListPayload | None:
        lock_acquired = self._profile_list_lock.acquire(blocking=False)
        if not lock_acquired:
            return None
        try:
            return self._profile_list_snapshot
        finally:
            self._profile_list_lock.release()

    def list_preset_order_profiles(self) -> ProfileListPayload:
        # Под общим локом: сборка item-ов читает и пополняет _profile_derived_cache.
        with self._profile_list_lock:
            preset, manifest = self.load_selected_preset()
            catalogs_signature, catalogs = load_strategy_catalogs_with_signature(self._app_paths, self._engine)
            items = [
                self._item_for_profile(
                    profile,
                    catalogs=catalogs,
                    catalogs_signature=catalogs_signature,
                    in_preset=True,
                    key=profile.key,
                    order=profile.index,
                )
                for profile in tuple(preset.profiles)
            ]
        items.sort(key=lambda item: int(getattr(item, "profile_index", 0) or 0))
        return ProfileListPayload(
            items=tuple(items),
            selected_preset_file_name=str(getattr(manifest, "file_name", "") or ""),
            selected_preset_name=str(getattr(manifest, "name", "") or ""),
        )

    def _current_profile_list_revision(self) -> tuple[object, ...]:
        preset_revision, _manifest, _source_text = self._selected_preset_revision()
        folder_state_started_at = time.perf_counter()
        folder_state = load_profile_folder_state()
        self._log_timing("profile_feature.folder_state.load", folder_state_started_at)
        return self._compose_profile_list_revision(preset_revision, folder_state)

    @staticmethod
    def _compose_profile_list_revision(
        preset_revision: tuple[object, ...],
        folder_state: dict[str, Any],
    ) -> tuple[object, ...]:
        return (
            *preset_revision,
            ("profile_folders", _profile_folder_state_revision(folder_state)),
            ("user_profiles", get_user_profiles_revision()),
        )

    def _list_profiles_locked(self) -> ProfileListPayload:
        total_started_at = time.perf_counter()
        preset_revision, manifest, source_text = self._selected_preset_revision()
        # Пресет загружается ДО чтения состояния папок: первый resolve
        # идентичности материализует новые профили в мету папок, и ревизия
        # списка обязана строиться уже поверх этой записи.
        preset, manifest = self._load_selected_preset_for_revision(preset_revision, manifest, source_text)
        folder_state_started_at = time.perf_counter()
        folder_state = load_profile_folder_state()
        self._log_timing("profile_feature.folder_state.load", folder_state_started_at)
        list_revision = self._compose_profile_list_revision(preset_revision, folder_state)
        snapshot = self._profile_list_snapshot
        if snapshot is not None and self._profile_list_snapshot_revision == list_revision:
            self._log_timing("profile_feature.list_profiles.cached", total_started_at)
            return snapshot
        revision_snapshot = self._profile_list_snapshots_by_revision.get(list_revision)
        if revision_snapshot is not None:
            self._profile_list_snapshots_by_revision.move_to_end(list_revision)
            self._profile_list_snapshot = revision_snapshot
            self._profile_list_snapshot_revision = list_revision
            self._log_timing("profile_feature.list_profiles.cached", total_started_at)
            return revision_snapshot

        templates_started_at = time.perf_counter()
        templates = self._load_profile_templates()
        self._log_timing("profile_feature.templates.load", templates_started_at)

        # Список показывает profile-ы ровно такими, как они записаны в файле.
        # Раньше profile с несколькими hostlist/ipset здесь молча разрезался,
        # разрез попадал в снапшот под неизменной ревизией файла и первая же
        # посторонняя правка записывала его на диск (теряя --name и *-exclude*).
        catalogs_started_at = time.perf_counter()
        catalogs_signature, catalogs = load_strategy_catalogs_with_signature(self._app_paths, self._engine)
        self._log_timing("profile_feature.strategy_catalogs.load", catalogs_started_at)

        items: list[ProfileListItem] = []

        sources_started_at = time.perf_counter()
        sources = self._profile_sources_cache.sources_for(preset_revision, preset, templates)
        self._log_timing("profile_feature.sources.build", sources_started_at)

        order_view = _ProfileOrderViewAdapter(
            resolve_profile_order_view(live_items_from_sources(sources), folder_state)
        )

        items_started_at = time.perf_counter()
        for index, source in enumerate(sources):
            self._yield_profile_payload_worker(index)
            item = self._item_for_profile(
                source.profile,
                catalogs=catalogs,
                catalogs_signature=catalogs_signature,
                in_preset=source.in_preset,
                key=source.key,
                order=source.order,
                order_view=order_view,
                user_template_key=getattr(source, "user_template_key", ""),
                resolved_display_name=getattr(source, "resolved_display_name", ""),
            )
            items.append(item)
        self._log_timing("profile_feature.profile_list_item.build", items_started_at)

        payload = ProfileListPayload(
            items=tuple(items),
            selected_preset_file_name=str(getattr(manifest, "file_name", "") or ""),
            selected_preset_name=str(getattr(manifest, "name", "") or ""),
        )
        self._profile_list_snapshot = payload
        self._profile_list_snapshot_revision = list_revision
        self._remember_profile_list_snapshot(list_revision, payload)
        self._log_timing("profile_feature.list_profiles.total", total_started_at)
        return payload

    def _remember_profile_list_snapshot(self, revision: tuple[object, ...], payload: ProfileListPayload) -> None:
        self._profile_list_snapshots_by_revision[revision] = payload
        self._profile_list_snapshots_by_revision.move_to_end(revision)
        limit = max(1, int(PROFILE_LIST_PAYLOAD_CACHE_LIMIT))
        while len(self._profile_list_snapshots_by_revision) > limit:
            self._profile_list_snapshots_by_revision.popitem(last=False)

    @staticmethod
    def _yield_profile_payload_worker(index: int) -> None:
        if index > 0 and index % 64 == 0:
            time.sleep(0)

    def count_enabled_profiles(self) -> int:
        preset, _manifest = self.load_selected_preset()
        return sum(1 for profile in preset.profiles if bool(getattr(profile, "enabled", False)))

    def get_profile_strategy_display_state(self, max_items: int = 2):
        from presets.display_state import ProfileStrategyDisplayState

        payload = self._profile_list_snapshot
        if payload is None:
            return ProfileStrategyDisplayState(summary="Профили", active_count=0)
        current_file_name = self._current_selected_preset_file_name()
        payload_file_name = str(getattr(payload, "selected_preset_file_name", "") or "").strip()
        if current_file_name and payload_file_name and current_file_name != payload_file_name:
            return ProfileStrategyDisplayState(summary="Профили", active_count=0)

        active_names = [
            item.display_name
            for item in payload.items
            if item.in_preset and item.enabled and item.strategy_id != "none"
        ]
        if not active_names:
            return ProfileStrategyDisplayState(summary="Не выбрана", active_count=0)
        if len(active_names) <= max_items:
            return ProfileStrategyDisplayState(
                summary=" • ".join(active_names),
                active_count=len(active_names),
            )
        return ProfileStrategyDisplayState(
            summary=" • ".join(active_names[:max_items]) + f" +{len(active_names) - max_items} ещё",
            active_count=len(active_names),
        )

    def get_enabled_profile_count_snapshot(self) -> int | None:
        details = self.get_profile_selection_details()
        if not details:
            return None
        return int(details.get("enabled_profile_count") or 0)

    def get_enabled_profile_icons_snapshot(self) -> tuple[tuple[str, str], ...] | None:
        """Значки включённых профилей без повторов: (имя значка, цвет), в порядке списка.

        Профилей может быть десятки на один сервис (YouTube TCP, YouTube QUIC...),
        поэтому одинаковые значки схлопываются. None — список профилей ещё не загружен.
        """
        payload = self._profile_list_snapshot
        if payload is None:
            return None
        current_file_name = self._current_selected_preset_file_name()
        payload_file_name = str(getattr(payload, "selected_preset_file_name", "") or "").strip()
        if current_file_name and payload_file_name and current_file_name != payload_file_name:
            return None

        from profile.icons import resolve_profile_icon

        seen: set[str] = set()
        named: list[tuple[str, str]] = []
        generic: list[tuple[str, str]] = []
        for item in payload.items:
            if not (item.in_preset and item.enabled):
                continue
            icon = resolve_profile_icon(item.display_name, item.match_lines)
            if icon.icon_name in seen:
                continue
            seen.add(icon.icon_name)
            # Узнаваемые значки сервисов идут раньше значков-инициалов.
            (generic if icon.icon_name.startswith("profile-initials:") else named).append(
                (icon.icon_name, icon.color)
            )
        return tuple(named + generic)

    def get_profile_selection_details(self, *, selected_profile_key: str = "", max_items: int = 2) -> dict[str, Any]:
        payload = self._profile_list_snapshot
        if payload is None:
            return {}
        current_file_name = self._current_selected_preset_file_name()
        payload_file_name = str(getattr(payload, "selected_preset_file_name", "") or "").strip()
        if current_file_name and payload_file_name and current_file_name != payload_file_name:
            return {}

        profile_items = [item for item in payload.items if item.in_preset]
        enabled_items = [item for item in profile_items if item.enabled]
        active_items = [item for item in enabled_items if item.strategy_id != "none"]

        selected_key = str(selected_profile_key or "").strip()
        if selected_key:
            for item in payload.items:
                if selected_key in {str(item.key or ""), str(item.persistent_key or "")}:
                    return {
                        "summary": str(item.strategy_name or item.display_name or "").strip(),
                        "selected_profile_name": str(item.display_name or "").strip(),
                        "profile_count": 1 if item.in_preset else 0,
                        "enabled_profile_count": 1 if item.in_preset and item.enabled else 0,
                        "active_strategy_count": 1 if item.in_preset and item.enabled and item.strategy_id != "none" else 0,
                    }

        active_names = [str(item.strategy_name or item.display_name or "").strip() for item in active_items]
        active_names = [name for name in active_names if name]
        if not active_names:
            summary = ""
        elif len(active_names) <= max_items:
            summary = " • ".join(active_names)
        else:
            summary = " • ".join(active_names[:max_items]) + f" +{len(active_names) - max_items} ещё"
        return {
            "summary": summary,
            "selected_profile_name": "",
            "profile_count": len(profile_items),
            "enabled_profile_count": len(enabled_items),
            "active_strategy_count": len(active_items),
        }

    def get_profile_setup(self, profile_key: str) -> ProfileSetupPayload | None:
        with self._profile_list_lock:
            return self._get_profile_setup_locked(profile_key)

    @staticmethod
    def _strategy_places(builtin_usage, catalog_name: str, sources) -> dict[str, tuple[StrategyPlace, ...]]:
        """Где стратегии каталога стоят в готовых пресетах, со ссылкой на
        профиль того же сервиса в открытом пресете и значком сервиса."""
        # Профиль из пресета важнее шаблона: по щелчку открывается он.
        profile_by_service: dict[str, str] = {}
        for source in sorted(tuple(sources or ()), key=lambda item: not item.in_preset):
            profile_by_service.setdefault(service_key(source.profile), source.key)
        icons: dict[str, ProfileIconSpec] = {}
        places: dict[str, tuple[StrategyPlace, ...]] = {}
        for entry_catalog, strategy_id in builtin_usage.services:
            if entry_catalog != catalog_name:
                continue
            rows = []
            for service, name, presets in builtin_usage.places(catalog_name, strategy_id):
                icon = icons.get(service)
                if icon is None:
                    icon = icons[service] = resolve_profile_icon(name, builtin_usage.service_match_lines.get(service, ()))
                rows.append(
                    StrategyPlace(
                        name=name,
                        presets=presets,
                        profile_key=profile_by_service.get(service, ""),
                        icon_name=icon.icon_name,
                        icon_color=icon.color,
                    )
                )
            places[strategy_id] = tuple(rows)
        return places

    def warm_strategy_usage(self) -> None:
        """Заранее считает частоту стратегий в готовых пресетах.

        Подсчёт разбирает все готовые пресеты и занимает доли секунды. Фоновый
        прогрев после запуска делает его один раз, чтобы первое открытие
        страницы профиля не платило за это.
        """
        catalogs_signature, catalogs = load_strategy_catalogs_with_signature(self._app_paths, self._engine)
        load_builtin_strategy_usage(self._app_paths, self._engine, catalogs, catalogs_signature)

    def _get_profile_setup_locked(self, profile_key: str) -> ProfileSetupPayload | None:
        key = str(profile_key or "").strip()
        if not key:
            return None

        preset_revision, manifest, source_text = self._selected_preset_revision()
        preset, _manifest = self._load_selected_preset_for_revision(preset_revision, manifest, source_text)
        catalogs_signature, catalogs = load_strategy_catalogs_with_signature(self._app_paths, self._engine)
        templates = self._load_profile_templates()
        source = find_profile_list_source(
            self._profile_sources_cache.sources_for(preset_revision, preset, templates),
            key,
        )
        if source is None:
            return None
        profile = source.profile
        core = self._profile_derived_cache.core_for(
            profile,
            catalogs=catalogs,
            catalogs_signature=catalogs_signature,
            app_paths=self._app_paths,
        )
        item = self._item_for_profile(
            profile,
            catalogs=catalogs,
            catalogs_signature=catalogs_signature,
            in_preset=source.in_preset,
            key=source.key,
            order=source.order,
            user_template_key=getattr(source, "user_template_key", ""),
            resolved_display_name=getattr(source, "resolved_display_name", ""),
        )
        raw_strategy_text = "\n".join(getattr(profile.strategy, "strategy_lines", ()) or ())
        editable = core.editable
        strategy_states, strategy_open_group = self._state_store.get_strategy_list_marks(
            profile.persistent_key,
            tuple(core.strategy_entries),
        )
        builtin_usage = load_builtin_strategy_usage(self._app_paths, self._engine, catalogs, catalogs_signature)
        usage_catalog = catalog_name_for_profile(profile)
        return ProfileSetupPayload(
            item=item,
            strategy_entries=dict(core.strategy_entries),
            strategy_states=strategy_states,
            strategy_usage=builtin_usage.for_profile(profile, usage_catalog),
            strategy_places=self._strategy_places(
                builtin_usage,
                usage_catalog,
                self._profile_sources_cache.sources_for(preset_revision, preset, templates),
            ),
            strategy_experience=self._state_store.get_strategy_experience(profile.persistent_key),
            raw_profile_text=core.raw_profile_text,
            raw_strategy_text=raw_strategy_text,
            match_summary=core.match_summary,
            editable_filter_kind=editable.filter_kind,
            editable_filter_value=editable.filter_value,
            editable_filter_enabled=editable.filter_editable,
            editable_filter_role=editable.filter_role,
            # Из доступных типов убираем те, что превратили бы профиль в
            # дубликат соседа по пресету (пара «Все сайты» hostlist/ipset).
            editable_filter_kinds=filter_kinds_without_preset_duplicates(
                editable,
                profile,
                preset.profiles,
                core.editable_filter_kinds,
                self._app_paths,
            ),
            in_range=editable.in_range,
            out_range=editable.out_range,
            **_programs_payload_fields(preset, profile),
            current_strategy_state=strategy_states.get(str(item.strategy_id or "").strip(), ProfileStrategyState()),
            strategy_open_group=strategy_open_group,
            strategy_grouping=self._state_store.get_grouping(),
            preset_preamble_text="\n".join(preset.preamble_lines),
        )

    def set_profile_enabled(
        self,
        profile_key: str,
        enabled: bool,
        *,
        filter_kind: str = "",
        filter_value: str = "",
    ) -> str | None:
        preset, _manifest = self.load_selected_preset()
        index = resolve_preset_profile_reference_index(preset, profile_key)
        if index is not None:
            if bool(preset.profiles[index].enabled) == bool(enabled):
                return preset.profiles[index].key
            preset = with_profile_enabled(preset, index, bool(enabled))
            self._commit_preset_or_raise(preset, expect=_expect_profile_enabled(index, bool(enabled)))
            return preset.profiles[index].key if 0 <= index < len(preset.profiles) else None

        if profile_key.startswith("template:") and enabled:
            preset, resolved_key = self._append_template_profile_to_preset(
                preset,
                profile_key,
                filter_kind=filter_kind,
                filter_value=filter_value,
            )
            if not resolved_key:
                return None
            self.save_selected_preset(preset)
            return resolved_key
        return None

    def apply_strategy(self, profile_key: str, strategy_id: str) -> StrategyApplyResult:
        result = self._apply_strategy_once(profile_key, strategy_id)
        if result.status in {"profile_missing", "stale_reloaded"} and result.should_reload:
            self._invalidate_selected_preset_snapshot()
            return self._apply_strategy_once(profile_key, strategy_id)
        return result

    def _apply_strategy_once(self, profile_key: str, strategy_id: str) -> StrategyApplyResult:
        strategy_id = str(strategy_id or "").strip()
        if not strategy_id or strategy_id in {"none", "custom"}:
            return _strategy_apply_result("not_applicable", strategy_id=strategy_id)

        setup = self.get_profile_setup(profile_key)
        if setup is None:
            return _strategy_apply_result("profile_missing", strategy_id=strategy_id, should_reload=True)
        if setup.item.in_preset and not setup.item.enabled:
            return _strategy_apply_result(
                "not_applicable",
                profile_key=setup.item.key,
                strategy_id=strategy_id,
                should_reload=True,
                message="profile_disabled",
            )
        if setup.item.list_type == "custom":
            return _strategy_apply_result(
                "not_applicable",
                profile_key=setup.item.key,
                strategy_id=strategy_id,
                should_reload=True,
                message="custom_profile",
            )
        entry = setup.strategy_entries.get(strategy_id)
        if entry is None:
            return _strategy_apply_result(
                "not_applicable",
                profile_key=setup.item.key,
                strategy_id=strategy_id,
                should_reload=True,
                message="strategy_entry_missing",
            )
        entry_lines = entry.args.splitlines()
        if (
            setup.item.in_preset
            and setup.item.enabled
            and str(setup.item.strategy_id or "").strip() == strategy_id
        ):
            return self._declare_blobs_of_applied_strategy(setup.item.key, strategy_id, entry_lines)

        preset, _manifest = self.load_selected_preset()
        resolved_key = profile_key
        list_structure_changed = False
        if profile_key.startswith("template:"):
            preset, resolved_key = self._append_template_profile_to_preset(preset, profile_key)
            if not resolved_key:
                return _strategy_apply_result(
                    "profile_missing",
                    strategy_id=strategy_id,
                    should_reload=True,
                    message="template_profile_missing",
                )
            list_structure_changed = True

        index = resolve_preset_profile_reference_index(preset, resolved_key)
        if index is None:
            return _strategy_apply_result(
                "profile_missing",
                strategy_id=strategy_id,
                should_reload=True,
                message="profile_index_missing",
            )
        preset, whole_strategy_lines = with_profile_ready_strategy(preset, index, entry_lines)
        return self._commit_applied_strategy(
            with_profile_enabled(preset, index, True),
            index=index,
            strategy_lines=entry_lines,
            whole_strategy_lines=whole_strategy_lines,
            strategy_id=strategy_id,
            changed_profile_key="" if list_structure_changed else resolved_key,
            fallback_profile_key=resolved_key,
            list_structure_changed=list_structure_changed,
        )

    def _commit_applied_strategy(
        self,
        preset: Preset,
        *,
        index: int,
        strategy_lines: list[str],
        whole_strategy_lines: tuple[str, ...] | None,
        strategy_id: str,
        changed_profile_key: str,
        fallback_profile_key: str,
        list_structure_changed: bool = False,
    ) -> StrategyApplyResult:
        """Общий конец явного выбора готовой стратегии: фейки, запись, результат.

        Пользователь выбрал стратегию — в преамбулу пресета дописываются
        объявления ``--blob=`` для её фейков, которых в пресете ещё нет
        (см. ``profile.preset_blob_declarations``). Пресет сохраняется обычным
        путём, поэтому эти строки видны в тексте пресета.
        """
        preset, blob_report = self._with_strategy_blob_declarations(preset, strategy_lines)
        blob_warnings = blob_report.user_warnings()
        change_kind = "preset_structure" if list_structure_changed else "strategy_only"
        write_failure = self._commit_preset(
            preset,
            content_change_kind=change_kind,
            changed_profile_key=changed_profile_key,
            expect=_expect_strategy_lines(index, strategy_lines, whole_strategy_lines=whole_strategy_lines),
        )
        applied_key = preset.profiles[index].key if 0 <= index < len(preset.profiles) else ""
        if write_failure:
            return _strategy_apply_result(
                "write_failed",
                profile_key=applied_key or fallback_profile_key,
                strategy_id=strategy_id,
                should_reload=True,
                message=write_failure,
            )
        result = _strategy_apply_result(
            "applied",
            profile_key=applied_key,
            strategy_id=strategy_id,
            change_kind=change_kind,
            list_structure_changed=list_structure_changed,
            profile_payload_changed=True,
            profile_list_item_changed=True,
            summary_changed=True,
            runtime_apply_needed=True,
        )
        return replace(result, blob_warnings=blob_warnings) if blob_warnings else result

    def _declare_blobs_of_applied_strategy(
        self,
        profile_key: str,
        strategy_id: str,
        strategy_lines: list[str],
    ) -> StrategyApplyResult:
        """Повторный явный выбор уже стоящей стратегии.

        Стратегия в пресете уже есть, но пользователь снова её выбрал — это
        явное действие, поэтому недостающие объявления её фейков (``--blob=``)
        дописываются в пресет. Больше ничего не меняется; если всё объявлено,
        запись не делается.
        """
        preset, _manifest = self.load_selected_preset()
        updated, blob_report = self._with_strategy_blob_declarations(preset, strategy_lines)
        blob_warnings = blob_report.user_warnings()
        if updated is preset:
            result = _strategy_apply_result("already_applied", profile_key=profile_key, strategy_id=strategy_id)
            return replace(result, blob_warnings=blob_warnings) if blob_warnings else result
        write_failure = self._commit_preset(
            updated,
            content_change_kind="strategy_only",
            changed_profile_key=profile_key,
            expect=_expect_blobs_declared(blob_report.added),
        )
        if write_failure:
            return _strategy_apply_result(
                "write_failed",
                profile_key=profile_key,
                strategy_id=strategy_id,
                should_reload=True,
                message=write_failure,
            )
        result = _strategy_apply_result(
            "already_applied",
            profile_key=profile_key,
            strategy_id=strategy_id,
            runtime_apply_needed=True,
        )
        return replace(result, blob_warnings=blob_warnings) if blob_warnings else result

    def _with_strategy_blob_declarations(self, preset: Preset, strategy_lines):
        from .preset_blob_declarations import BlobDeclarationReport, with_declared_blobs

        if self._engine != ENGINE_WINWS2:
            return preset, BlobDeclarationReport()

        updated, report = with_declared_blobs(
            preset,
            strategy_lines,
            getattr(self._profile_services, "load_fakes_catalog", None),
        )
        if report.added:
            log(f"ProfilePresetService: в пресет добавлены фейки стратегии: {', '.join(report.added)}", "INFO")
        if report.conflicts:
            log(
                "ProfilePresetService: пресет объявляет фейки иначе, чем реестр (оставлено как в пресете): "
                + ", ".join(report.conflicts),
                "INFO",
            )
        for warning in report.user_warnings():
            log(f"ProfilePresetService: {warning}", "WARNING")
        return updated, report

    def set_current_strategy_state(
        self,
        profile_key: str,
        *,
        rating: str | None = None,
        favorite: bool | None = None,
        clear: bool = False,
    ) -> ProfileStrategyState | None:
        setup = self.get_profile_setup(profile_key)
        if setup is None:
            return None
        return self.set_strategy_state(
            setup.item.persistent_key,
            setup.item.strategy_id,
            rating=rating,
            favorite=favorite,
            clear=clear,
        )

    def set_strategy_open_group(self, profile_key: str, group_key: str) -> bool:
        """Запоминает, какую группу готовых стратегий человек оставил открытой."""
        persistent_key = self._persistent_key_for_profile(profile_key)
        if not persistent_key:
            return False
        return self._state_store.set_open_group(persistent_key, str(group_key or ""))

    def set_strategy_grouping(self, grouping: str) -> bool:
        """Запоминает, по чему человек сгруппировал списки готовых стратегий."""
        return self._state_store.set_grouping(str(grouping or ""))

    def set_strategy_state(
        self,
        profile_key: str,
        strategy_id: str,
        *,
        rating: str | None = None,
        favorite: bool | None = None,
        clear: bool = False,
    ) -> ProfileStrategyState | None:
        persistent_key = self._persistent_key_for_profile(profile_key)
        strategy_id = str(strategy_id or "").strip()
        if not persistent_key or strategy_id in {"", "none", "custom"}:
            return None
        current_state = self._state_store.get_strategy_state(persistent_key, strategy_id)
        next_state = ProfileStrategyState(
            rating=str(rating or "").strip().lower() if rating is not None else current_state.rating,
            favorite=bool(favorite) if favorite is not None else current_state.favorite,
        )
        if clear:
            if current_state == ProfileStrategyState():
                return current_state
            self._state_store.clear_strategy_state(persistent_key, strategy_id)
            self._invalidate_profile_list_snapshot()
            return ProfileStrategyState()
        if next_state == current_state:
            return current_state
        state = self._state_store.set_strategy_state(
            persistent_key,
            strategy_id,
            rating=rating,
            favorite=favorite,
        )
        self._invalidate_profile_list_snapshot()
        return state

    def update_winws2_editable_settings(
        self,
        profile_key: str,
        *,
        filter_kind: str,
        filter_value: str,
        in_range: str,
        out_range: str,
        programs: str | None = None,
        programs_negated: bool = False,
    ) -> tuple[str, str] | None:
        """Правит только изменённые настройки profile.

        ``programs`` — программы профиля (``--filter-applist``, список в начале пресета, ``profile.program_lists``);
        None — не менять, пустая строка — снять ограничение.

        Диапазоны — настройки profile-а: строки до первой ``--lua-desync``
        (см. ``profile.strategy_shape``); строки внутри составной стратегии
        не меняются.
        """
        preset, _manifest = self.load_selected_preset()
        index = resolve_preset_profile_reference_index(preset, profile_key)
        if index is None:
            return None
        old_persistent_key = str(preset.profiles[index].persistent_key or "").strip()
        current = read_editable_profile_settings(preset.profiles[index])
        next_filter_kind = str(filter_kind or "").strip().lower()
        if next_filter_kind != current.filter_kind:
            resolved = resolve_filter_kind_switch(current, next_filter_kind, self._app_paths)
            if not resolved.allowed or filter_kind_switch_creates_preset_duplicate(
                preset.profiles[index],
                preset.profiles,
                current,
                resolved,
            ):
                next_filter_kind = current.filter_kind
                next_filter_value = current.filter_value
            else:
                next_filter_kind = resolved.filter_kind
                next_filter_value = resolved.filter_value
        else:
            next_filter_value = normalize_filter_value(filter_value or current.filter_value, next_filter_kind, filter_role=current.filter_role)
            if not filter_value_is_file_reference(next_filter_value):
                next_filter_value = current.filter_value
        next_settings = EditableProfileSettings(
            filter_kind=next_filter_kind,
            filter_value=next_filter_value,
            filter_role=current.filter_role,
            in_range=in_range,
            out_range=out_range,
        )
        from .program_lists import normalize_programs, read_profile_programs, with_profile_programs

        programs_change = None
        if programs is not None and self._engine == ENGINE_WINWS2:
            current_programs = read_profile_programs(preset, preset.profiles[index])
            wanted = normalize_programs(programs)
            wanted_negated = bool(programs_negated) and bool(wanted)
            if not current_programs.from_file and (wanted, wanted_negated) != (current_programs.programs, current_programs.negated):
                programs_change = (wanted, wanted_negated)
        if (
            current.filter_kind == next_settings.filter_kind
            and current.filter_value == next_settings.filter_value
            and current.filter_role == next_settings.filter_role
            and current.in_range == next_settings.in_range
            and current.out_range == next_settings.out_range
            and programs_change is None
        ):
            return old_persistent_key, old_persistent_key
        preset = with_editable_profile_settings(preset, index, next_settings)
        if programs_change is not None:
            preset = with_profile_programs(preset, index, programs_change[0], negated=programs_change[1])
        self._commit_preset_or_raise(preset, expect=_expect_editable_settings(index, next_settings))
        return self._profile_edit_result(preset, index, old_persistent_key)

    def get_preset_program_rule(self):
        """Общее правило выбранного пресета: «только эти программы» / «никогда не трогать эти программы»."""
        from .program_lists import read_preset_program_rule

        preset, _manifest = self.load_selected_preset()
        return read_preset_program_rule(preset)

    def set_preset_program_rule(self, mode: str, programs):
        """Записать общее правило программ в выбранный пресет (первые профили без действий, ``program_lists``)."""
        from .program_lists import read_preset_program_rule, with_preset_program_rule

        def _edit(preset: Preset):
            updated = with_preset_program_rule(preset, mode, programs)
            wanted = read_preset_program_rule(updated)

            def _expect(stored: Preset) -> str:
                actual = read_preset_program_rule(stored)
                return "" if actual == wanted else f"program_rule_mismatch_after_write: expected={wanted} actual={actual}"

            return updated, wanted, _expect

        _file_name, result = self.edit_selected_preset(_edit, content_change_kind="preset_structure")
        return result

    def update_profile_raw_text(self, profile_key: str, raw_text: str) -> tuple[str, str] | None:
        preset, _manifest = self.load_selected_preset()
        index = resolve_preset_profile_reference_index(preset, profile_key)
        if index is None:
            return None
        old_persistent_key = str(preset.profiles[index].persistent_key or "").strip()
        normalized_text = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if profile_raw_text(preset.profiles[index]) == normalized_text:
            return old_persistent_key, old_persistent_key
        preset = with_profile_raw_text(preset, index, raw_text)
        # Сверяем с тем, как текст ляжет в файл после разбора, а не с вводом:
        # ведущий «# комментарий» первого профиля (у него нет строки --new)
        # по формату относится к шапке пресета — он сохраняется там, и это не
        # «файл не совпал после записи».
        expected_text = profile_raw_text(preset.profiles[index]) if index < len(preset.profiles) else normalized_text
        self._commit_preset_or_raise(preset, expect=_expect_profile_raw_text(index, expected_text))
        return self._profile_edit_result(preset, index, old_persistent_key)

    def _profile_edit_result(self, preset: Preset, index: int, old_persistent_key: str) -> tuple[str, str] | None:
        """Пара (old_persistent_key, new_persistent_key) после успешного
        сохранения preset. Идентичность стабильна: сервис точно знает, какой
        профиль правился, поэтому сначала обновляет снапшот реестра для его
        uid, а затем reload через `_restamp_profile_identities` возвращает
        тот же uid — миграция меты не нужна."""
        if not (0 <= index < len(preset.profiles)):
            return None
        old_key = str(old_persistent_key or "").strip()
        self._update_identity_registry_for_edit(old_key, preset.profiles[index])
        try:
            reloaded, _manifest = self.load_selected_preset()
            profiles = reloaded.profiles
        except Exception:
            hidden_error()
            profiles = preset.profiles
        if not (0 <= index < len(profiles)):
            profiles = preset.profiles
        new_persistent_key = str(profiles[index].persistent_key or "").strip()
        if new_persistent_key:
            return old_key, new_persistent_key
        positional_key = str(preset.profiles[index].key or "").strip()
        return old_key, positional_key

    def _update_identity_registry_for_edit(self, edited_uid: str, profile: Profile) -> None:
        """Закрепляет за uid редактируемого профиля его новый контент в
        реестре. Без этого профиль без имени, у которого правка меняет
        match-сигнатуру, не сматчился бы resolver-ом и получил бы новый uid
        (потеря папки/рейтингов)."""
        if not is_profile_uid(edited_uid):
            return
        try:
            registry = normalize_identity_registry(get_profile_identity_registry(self._engine))
            if edited_uid not in registry:
                return
            entry = _identity_entry(profile)
            if registry.get(edited_uid) != entry:
                registry[edited_uid] = entry
                set_profile_identity_registry(self._engine, registry)
        except Exception as exc:
            log(f"ProfilePresetService: не удалось обновить реестр идентичности после правки: {exc}", "DEBUG")

    def validate_list_file_text(self, kind: str, text: str) -> tuple[tuple[int, str], ...]:
        return validate_profile_list_file_text(kind, text)

    def save_profile_list_file_text(
        self,
        profile_key: str,
        text: str,
        *,
        filter_kind: str = "",
        filter_value: str = "",
    ) -> ProfileListFileEditorState | None:
        profile = self._resolve_profile(profile_key)
        if profile is None:
            # Тихий return None здесь превращался в «Список сохранён.» в UI
            # без записи на диск — протухший ключ профиля обязан быть ошибкой.
            raise ValueError("Profile не найден: обновите список profile-ов и повторите сохранение.")
        profile = self._profile_with_filter_override(
            profile,
            filter_kind=filter_kind,
            filter_value=filter_value,
        )
        reference = profile_list_file_reference(profile, self._lists_root())
        if not reference.editable or not reference.file_name:
            raise ValueError(reference.error_text or "Файл списка недоступен для редактирования.")
        invalid_lines = validate_profile_list_file_text(reference.kind, text)
        if invalid_lines:
            line, value = invalid_lines[0]
            raise ValueError(f"Строка {line}: неверная запись `{value}`.")
        text_parts = read_profile_list_file_text_parts(self._lists_root(), reference)
        if text_parts.user_text == str(text or ""):
            return self._list_editor_state_for_profile(profile)
        write_profile_list_file_text(self._lists_root(), reference, text)
        return self._list_editor_state_for_profile(profile)

    def get_profile_list_file_editor_state(
        self,
        profile_key: str,
        *,
        filter_kind: str = "",
        filter_value: str = "",
    ) -> ProfileListFileEditorState | None:
        profile = self._resolve_profile(profile_key)
        if profile is None:
            return None
        profile = self._profile_with_filter_override(
            profile,
            filter_kind=filter_kind,
            filter_value=filter_value,
        )
        return self._list_editor_state_for_profile(profile)

    def set_profile_filter_kind(self, profile_key: str, filter_kind: str) -> tuple[str, str] | None:
        filter_kind = str(filter_kind or "").strip().lower()
        if filter_kind not in {"hostlist", "ipset"}:
            return None

        preset, _manifest = self.load_selected_preset()
        index = resolve_preset_profile_reference_index(preset, profile_key)
        if index is None:
            return None
        profile = preset.profiles[index]
        old_persistent_key = str(profile.persistent_key or "").strip()
        current = read_editable_profile_settings(profile)
        if not current.filter_editable:
            return None
        if current.filter_kind == filter_kind:
            return old_persistent_key, old_persistent_key
        resolved = resolve_filter_kind_switch(current, filter_kind, self._app_paths)
        if not resolved.allowed:
            return None
        if filter_kind_switch_creates_preset_duplicate(profile, preset.profiles, current, resolved):
            return None

        next_settings = EditableProfileSettings(
            filter_kind=resolved.filter_kind,
            filter_value=resolved.filter_value,
            filter_role=current.filter_role,
            in_range=current.in_range,
            out_range=current.out_range,
        )
        preset = with_editable_profile_settings(preset, index, next_settings)
        self._commit_preset_or_raise(preset, expect=_expect_editable_settings(index, next_settings))
        return self._profile_edit_result(preset, index, old_persistent_key)

    def delete_profile(self, profile_key: str) -> bool:
        preset, _manifest = self.load_selected_preset()
        index = resolve_preset_profile_reference_index(preset, profile_key)
        if index is None:
            return False
        preset = with_profile_deleted(preset, index)
        self.save_selected_preset(preset)
        return True

    def duplicate_profile(self, profile_key: str) -> str | None:
        preset, _manifest = self.load_selected_preset()
        index = resolve_preset_profile_reference_index(preset, profile_key)
        if index is None:
            return None
        preset = with_profile_duplicated(preset, index)
        self.save_selected_preset(preset)
        duplicate_index = index + 1
        return preset.profiles[duplicate_index].key if 0 <= duplicate_index < len(preset.profiles) else None

    def move_profile_before(
        self,
        source_profile_key: str,
        destination_profile_key: str,
        *,
        destination_folder_key: str = "",
    ) -> str | None:
        return self._move_profile_in_folder(
            "before",
            source_profile_key,
            destination_profile_key=destination_profile_key,
            destination_folder_key=destination_folder_key,
        )

    def move_profile_after(
        self,
        source_profile_key: str,
        destination_profile_key: str,
        *,
        destination_folder_key: str = "",
    ) -> str | None:
        return self._move_profile_in_folder(
            "after",
            source_profile_key,
            destination_profile_key=destination_profile_key,
            destination_folder_key=destination_folder_key,
        )

    def move_profile_to_end(self, profile_key: str) -> str | None:
        return self._move_profile_in_folder("end", profile_key)

    def move_profile_to_folder(self, profile_key: str, folder_key: str) -> str | None:
        target_folder = str(folder_key or "").strip()
        if not target_folder:
            return None
        return self._move_profile_in_folder("folder", profile_key, destination_folder_key=target_folder)

    def _move_profile_in_folder(
        self,
        action: str,
        source_profile_key: str,
        *,
        destination_profile_key: str = "",
        destination_folder_key: str = "",
    ) -> str | None:
        sources = self._profile_sources_for_folder_order()
        source = find_profile_list_source(sources, source_profile_key)
        if source is None:
            return None
        destination_key = ""
        if action in {"before", "after"}:
            destination = find_profile_list_source(sources, destination_profile_key)
            if destination is None:
                return None
            destination_key = destination.profile.persistent_key
        # План строится от отображаемого порядка (единый резолвер), поэтому
        # сохранённое состояние всегда совпадает с тем, что видит пользователь.
        with profile_folder_state_lock():
            planned = plan_profile_move(
                live_items_from_sources(sources),
                load_profile_folder_state(),
                action=action,
                source_key=source.profile.persistent_key,
                destination_key=destination_key,
                destination_folder_key=str(destination_folder_key or "").strip(),
            )
            if planned is None:
                return source.key
            save_profile_folder_state(planned)
        self._invalidate_profile_list_snapshot()
        return source.key

    def move_preset_profile_before(self, source_profile_key: str, destination_profile_key: str) -> PresetProfileMoveResult | None:
        preset, _manifest = self.load_selected_preset()
        source_index = resolve_preset_profile_row_index(preset, source_profile_key)
        destination_index = resolve_preset_profile_row_index(preset, destination_profile_key)
        return self._move_preset_profile_to_index(preset, source_index, destination_index)

    def move_preset_profile_after(self, source_profile_key: str, destination_profile_key: str) -> PresetProfileMoveResult | None:
        preset, _manifest = self.load_selected_preset()
        source_index = resolve_preset_profile_row_index(preset, source_profile_key)
        destination_index = resolve_preset_profile_row_index(preset, destination_profile_key)
        if destination_index is not None:
            destination_index += 1
        return self._move_preset_profile_to_index(preset, source_index, destination_index)

    def move_preset_profile_to_end(self, profile_key: str) -> PresetProfileMoveResult | None:
        preset, _manifest = self.load_selected_preset()
        source_index = resolve_preset_profile_row_index(preset, profile_key)
        return self._move_preset_profile_to_index(preset, source_index, len(preset.profiles))

    def create_user_profile(self, *, name: str, protocol: str, ports: str) -> str:
        # Кэши шаблонов и списка ключуются ревизией user_profiles —
        # запись настроек инвалидирует их сама, без ручных вызовов.
        return create_user_profile(self._app_paths, name=name, protocol=protocol, ports=ports)

    def _move_preset_profile_to_index(self, preset: Preset, source_index: int | None, destination_index: int | None) -> PresetProfileMoveResult | None:
        if source_index is None or destination_index is None:
            return None
        if source_index < 0 or source_index >= len(preset.profiles):
            return None
        destination = max(0, min(int(destination_index), len(preset.profiles)))
        if source_index == destination or source_index + 1 == destination:
            key = preset.profiles[source_index].key
            return PresetProfileMoveResult(profile_key=key, key_map={key: key})
        updated = with_profile_moved(preset, source_index, destination)
        key_map = build_preset_profile_key_map(tuple(preset.profiles), tuple(updated.profiles))
        moved_key = str(preset.profiles[source_index].key or "")
        self.save_selected_preset(updated)
        return PresetProfileMoveResult(profile_key=key_map.get(moved_key, moved_key), key_map=key_map)

    def update_user_profile(self, profile_id: str, *, name: str, protocol: str, ports: str) -> int:
        old_row, new_row = update_user_profile(self._app_paths, profile_id, name=name, protocol=protocol, ports=ports)
        # Сброс нужен не из-за user_profiles (их ревизия в ключах кэшей),
        # а потому что ниже переписываются файлы пресетов в обход save_selected_preset.
        self._invalidate_profile_list_snapshot()

        def _update(preset: Preset, indexes: list[int]) -> Preset:
            for index in indexes:
                preset = with_profile_user_match(
                    preset,
                    index,
                    name=new_row["name"],
                    protocol=new_row["protocol"],
                    ports=new_row["ports"],
                    hostlist=new_row["hostlist"],
                    ipset=new_row["ipset"],
                )
            return preset

        return self._edit_profiles_created_from_user_profile(old_row, _update, keep_identity=True)

    def delete_user_profile(self, profile_id: str) -> int:
        old_row = delete_user_profile(self._app_paths, profile_id)
        self._invalidate_profile_list_snapshot()

        def _delete(preset: Preset, indexes: list[int]) -> Preset:
            for index in sorted(indexes, reverse=True):
                preset = with_profile_deleted(preset, index)
            return preset

        return self._edit_profiles_created_from_user_profile(old_row, _delete)

    def _edit_profiles_created_from_user_profile(self, row: dict[str, str], edit, *, keep_identity: bool = False) -> int:
        """Правит во всех пользовательских пресетах только profile-ы, созданные
        из этого пользовательского profile.

        Такой profile узнаётся по двум признакам сразу: имя (`--name` /
        `--comment`) совпадает с именем пользовательского profile, и его
        hostlist/ipset — это собственные файлы этого profile
        (`lists/<id>.txt` / `lists/ipset-<id>.txt`). Одноимённые profile-ы с
        другими списками — чужие, их не трогаем. Встроенные пресеты не
        меняются вовсе: правка создала бы их пользовательскую копию.
        """
        if not str(row.get("name") or "").strip():
            return 0
        list_manifests = getattr(self._presets, "list_preset_manifests", None)
        read_source = getattr(self._presets, "read_preset_source_by_file_name", None)
        save_source = getattr(self._presets, "save_preset_source_by_file_name", None)
        if not callable(list_manifests) or not callable(read_source) or not callable(save_source):
            return 0
        changed_profiles = 0
        identity_moves: dict[str, list[tuple[dict[str, str], dict[str, str]]]] = {}
        for launch_method in sorted(PRESET_LAUNCH_METHODS):
            engine = _engine_for_method(launch_method)
            for manifest in list_manifests(launch_method):
                file_name = str(getattr(manifest, "file_name", "") or "").strip()
                if not file_name or _is_builtin_preset_manifest(manifest):
                    continue
                source_text = str(read_source(launch_method, file_name) or "")
                if str(row["name"]).casefold() not in source_text.casefold():
                    continue
                preset = parse_preset_text(source_text, engine=engine, source_name=file_name)
                indexes = [
                    profile.index
                    for profile in preset.profiles
                    if _profile_created_from_user_profile(profile, row)
                ]
                if not indexes:
                    continue
                edited = edit(preset, indexes)
                save_source(launch_method, file_name, serialize_preset(edited))
                changed_profiles += len(indexes)
                if keep_identity:
                    identity_moves.setdefault(engine, []).extend(
                        (_identity_entry(preset.profiles[index]), _identity_entry(edited.profiles[index]))
                        for index in indexes
                        if index < len(edited.profiles)
                    )
        for engine, moves in identity_moves.items():
            self._move_identity_registry_entries(engine, moves)
        if changed_profiles:
            self._invalidate_selected_preset_snapshot()
        return changed_profiles

    def _move_identity_registry_entries(
        self,
        engine: str,
        moves: list[tuple[dict[str, str], dict[str, str]]],
    ) -> None:
        """Переименование пользовательского profile меняет и имя, и списки
        (а значит сигнатуру) созданных из него profile-ов. Resolver не узнал
        бы их и выдал новые uid — папка и оценки стратегий потерялись бы.
        Поэтому записи реестра переезжают на новые (имя, сигнатура)."""
        try:
            registry = normalize_identity_registry(get_profile_identity_registry(engine))
            changed = False
            for old_entry, new_entry in moves:
                if old_entry == new_entry:
                    continue
                for uid, entry in list(registry.items()):
                    if entry == old_entry:
                        registry[uid] = dict(new_entry)
                        changed = True
            if changed:
                set_profile_identity_registry(engine, registry)
        except Exception as exc:
            log(f"ProfilePresetService: не удалось перенести идентичность после правки пользовательского profile: {exc}", "DEBUG")

    def profile_folder_reset_assignments(self) -> dict[str, str]:
        """Раскладка «по начальному правилу» для сброса папок: ключ каждого
        живого профиля (пресет + шаблоны) → папка от классификатора."""
        assignments: dict[str, str] = {}
        for source in self._profile_sources_for_folder_order():
            profile = getattr(source, "profile", None)
            key = str(getattr(profile, "persistent_key", "") or "").strip()
            if key:
                assignments[key] = classify_profile_folder(profile_classification_text(profile))
        return assignments

    def _profile_sources_for_folder_order(self):
        preset, _manifest = self.load_selected_preset()
        templates = self._load_profile_templates()
        return build_profile_list_sources(tuple(preset.profiles), templates)

    def _resolve_profile(self, profile_key: str) -> Profile | None:
        preset, _manifest = self.load_selected_preset()
        index = resolve_preset_profile_reference_index(preset, profile_key)
        if index is not None:
            return preset.profiles[index]
        if profile_key.startswith("template:"):
            return self._load_profile_templates().get(profile_key.split(":", 1)[1])
        return None

    def _persistent_key_for_profile(self, profile_key: str) -> str:
        profile = self._resolve_profile(profile_key)
        return str(getattr(profile, "persistent_key", "") or "").strip() if profile is not None else ""

    def _strategy_state_for_item(self, item: ProfileListItem) -> ProfileStrategyState:
        if not item.in_preset or not item.enabled or item.strategy_id in {"", "none", "custom"}:
            return ProfileStrategyState()
        return self._state_store.get_strategy_state(item.persistent_key, item.strategy_id)

    def _lists_root(self) -> Path:
        return Path(getattr(self._app_paths, "user_root", "")) / "lists"

    def _list_editor_state_for_profile(self, profile: Profile) -> ProfileListFileEditorState:
        reference = profile_list_file_reference(profile, self._lists_root())
        text_parts = read_profile_list_file_text_parts(self._lists_root(), reference)
        invalid_lines = validate_profile_list_file_text(reference.kind, text_parts.user_text) if reference.editable else ()
        base_entries_count = count_profile_list_entries(text_parts.base_text) if reference.editable else 0
        base_index = (
            HostlistIndex.from_texts(("base", text_parts.base_text))
            if reference.editable and reference.kind == "hostlist"
            else None
        )
        user_entries_count = count_profile_list_entries(
            text_parts.user_text if reference.editable else text_parts.final_text
        )
        return ProfileListFileEditorState(
            kind=reference.kind,
            display_path=reference.display_path,
            text=text_parts.final_text,
            base_text=text_parts.base_text,
            user_text=text_parts.user_text,
            base_display_path=reference.base_display_path,
            user_display_path=reference.user_display_path,
            editable=reference.editable,
            invalid_lines=invalid_lines,
            error_text=reference.error_text,
            base_entries_count=base_entries_count,
            user_entries_count=user_entries_count,
            base_index=base_index,
        )

    def _append_template_profile_to_preset(
        self,
        preset: Preset,
        profile_key: str,
        *,
        filter_kind: str = "",
        filter_value: str = "",
    ) -> tuple[Preset, str]:
        if not str(profile_key or "").startswith("template:"):
            return preset, ""

        template = self._load_profile_templates().get(str(profile_key).split(":", 1)[1])
        if template is None:
            return preset, ""

        current = read_editable_profile_settings(template)
        template = self._profile_with_filter_override(
            template,
            filter_kind=filter_kind or current.filter_kind,
            filter_value=filter_value or current.filter_value,
            out_range="-d8",
        )
        insert_at = new_profile_insert_index(preset)
        updated = append_profile_from_template(preset, template, enabled=True, position=insert_at)
        # Шаблон с фильтром по программам (--filter-applist=tankix) работает, только если список объявлен
        # выше: явное действие пользователя дописывает --applist= в преамбулу (preset_contract, пункт 5).
        from .program_lists import with_declared_program_lists

        updated, _added = with_declared_program_lists(updated, template)
        return updated, updated.profiles[insert_at].key if 0 <= insert_at < len(updated.profiles) else ""

    def _profile_with_filter_override(
        self,
        profile: Profile,
        *,
        filter_kind: str,
        filter_value: str,
        out_range: str = "",
    ) -> Profile:
        if profile.engine != self._engine:
            return profile

        kind = str(filter_kind or "").strip().lower()
        if kind not in {"hostlist", "ipset"}:
            return profile

        current = read_editable_profile_settings(profile)
        if not current.filter_editable:
            return profile
        if kind != current.filter_kind:
            resolved = resolve_filter_kind_switch(current, kind, self._app_paths)
            if not resolved.allowed:
                return profile
            kind = resolved.filter_kind
            value = resolved.filter_value
        else:
            value = normalize_filter_value(filter_value or current.filter_value, kind, filter_role=current.filter_role)
            if not value or not filter_value_is_file_reference(value):
                return profile

        return with_editable_profile(
            profile,
            EditableProfileSettings(
                filter_kind=kind,
                filter_value=value,
                filter_role=current.filter_role,
                in_range=current.in_range,
                out_range=out_range or current.out_range,
            ),
        )

    def _item_for_profile(
        self,
        profile: Profile,
        *,
        catalogs: dict[str, dict[str, StrategyEntry]],
        catalogs_signature: tuple[object, ...],
        in_preset: bool,
        key: str | None = None,
        order: int | None = None,
        order_view: "_ProfileOrderViewAdapter | None" = None,
        user_template_key: str = "",
        resolved_display_name: str = "",
    ) -> ProfileListItem:
        core = self._profile_derived_cache.core_for(
            profile,
            catalogs=catalogs,
            catalogs_signature=catalogs_signature,
            app_paths=self._app_paths,
        )
        folder = (order_view or _EMPTY_ORDER_VIEW).folder_for(profile)
        effective_strategy_id = core.strategy_id if in_preset and profile.enabled else "none"
        display_strategy_name = _profile_status_name(
            in_preset=in_preset,
            enabled=bool(profile.enabled),
            strategy_name=core.strategy_name,
        )
        state = (
            self._state_store.get_strategy_state(profile.persistent_key, effective_strategy_id)
            if effective_strategy_id not in {"", "none", "custom"}
            else ProfileStrategyState()
        )
        visible_name = str(resolved_display_name or profile.display_name or "").strip()
        return ProfileListItem(
            key=key or profile.key,
            persistent_key=profile.persistent_key,
            profile_index=profile.index if in_preset else -1,
            display_name=visible_name or "Профиль",
            enabled=profile.enabled if in_preset else False,
            in_preset=in_preset,
            strategy_id=effective_strategy_id,
            strategy_name=display_strategy_name,
            match_lines=tuple(profile.match.all_lines()),
            list_type=core.list_type,
            rating=state.rating,
            favorite=state.favorite,
            group=folder.key,
            group_name=folder.name,
            order=folder.position if folder.position is not None else (profile.index if order is None else int(order)),
            source_order=profile.index if order is None else int(order),
            group_rank=folder.rank,
            group_collapsed=folder.collapsed,
            user_profile_id=_user_profile_id_from_template_key(user_template_key),
            profile_name=profile.name,
            strategy_payload_scopes=core.strategy_payload_scopes if effective_strategy_id != "none" else (),
        )

    def _load_profile_templates(self) -> dict[str, Profile]:
        return self._load_profile_templates_cached(get_user_profiles_revision())

    @lru_cache(maxsize=4)
    def _load_profile_templates_cached(self, user_profiles_revision: str) -> dict[str, Profile]:
        # Токен не используется в теле: он ключует кэш, чтобы любая запись
        # user_profiles (в том числе из другого экземпляра сервиса) давала
        # свежие шаблоны без ручного cache_clear.
        del user_profiles_revision
        return load_profile_template_library(self._app_paths, self._engine)

    def _invalidate_selected_preset_snapshot(self) -> None:
        self._selected_preset_snapshot = None
        self._invalidate_profile_list_snapshot()

    def _invalidate_profile_list_snapshot(self) -> None:
        self._profile_list_snapshot = None
        self._profile_list_snapshot_revision = None
        self._profile_list_snapshots_by_revision.clear()
        self._profile_sources_cache.clear()
        # Полусекундная память отпечатка папки списков не должна пережить
        # явный сброс: иначе только что созданный файл списка не виден.
        forget = getattr(self.__dict__.get("_profile_derived_cache"), "forget_lists_signature", None)
        if callable(forget):
            forget()

    def _refresh_strategy_only_snapshots(self, profile_key: str) -> None:
        clean_profile_key = str(profile_key or "").strip()
        if not clean_profile_key:
            self._invalidate_selected_preset_snapshot()
            return
        self._selected_preset_snapshot = None
        setup = self.get_profile_setup(clean_profile_key)
        item = getattr(setup, "item", None)
        if item is None:
            self._invalidate_profile_list_snapshot()
            return
        if not self._replace_profile_list_snapshot_item(clean_profile_key, item):
            self._invalidate_profile_list_snapshot()

    def _replace_profile_list_snapshot_item(self, profile_key: str, item: ProfileListItem) -> bool:
        with self._profile_list_lock:
            payload = self._profile_list_snapshot
            if payload is None:
                # Снимок другой ревизии подставлять под текущую нельзя: False
                # сбросит прежние снимки, и список пересоберётся честно.
                return not self._profile_list_snapshots_by_revision
            clean_profile_key = str(profile_key or "").strip()
            replacement_keys = {
                clean_profile_key,
                str(getattr(item, "key", "") or "").strip(),
                str(getattr(item, "persistent_key", "") or "").strip(),
            }
            replacement_keys.discard("")
            items: list[ProfileListItem] = []
            replaced = False
            for current in tuple(getattr(payload, "items", ()) or ()):
                current_keys = {
                    str(getattr(current, "key", "") or "").strip(),
                    str(getattr(current, "persistent_key", "") or "").strip(),
                }
                current_keys.discard("")
                if not replaced and replacement_keys & current_keys:
                    items.append(_with_list_placement_of(item, current))
                    replaced = True
                    continue
                items.append(current)
            if not replaced:
                return False
            list_revision = self._current_profile_list_revision()
            updated_payload = replace(payload, items=tuple(items))
            self._profile_list_snapshot = updated_payload
            self._profile_list_snapshot_revision = list_revision
            self._remember_profile_list_snapshot(list_revision, updated_payload)
            return True

    def _current_selected_preset_file_name(self) -> str:
        file_name_getter = getattr(self._presets, "get_selected_source_preset_file_name", None)
        if callable(file_name_getter):
            return str(file_name_getter(self._launch_method) or "").strip()
        manifest_getter = getattr(self._presets, "get_selected_source_preset_manifest", None)
        if callable(manifest_getter):
            manifest = manifest_getter(self._launch_method)
            return str(getattr(manifest, "file_name", "") or "").strip()
        return ""

    def _selected_preset_revision(self) -> tuple[tuple[object, ...], object, str | None]:
        manifest_getter = getattr(self._presets, "get_selected_source_preset_manifest", None)
        path_getter = getattr(self._presets, "get_selected_source_path", None)
        if callable(manifest_getter) and callable(path_getter):
            manifest = manifest_getter(self._launch_method)
            path = Path(path_getter(self._launch_method))
            revision = (
                self._launch_method,
                str(getattr(manifest, "file_name", "") or ""),
                str(path),
                *path_cache_signature(path),
            )
            return revision, manifest, None

        source_text, manifest = self._presets.read_selected_preset_source(self._launch_method)
        revision = (
            self._launch_method,
            str(getattr(manifest, "file_name", "") or ""),
            len(source_text),
            hash(source_text),
        )
        return revision, manifest, source_text

    def _log_timing(self, label: str, started_at: float) -> None:
        log_ui_timing_since(
            "feature",
            "profile",
            label,
            started_at,
            important=True,
        )


def _engine_for_method(launch_method: str) -> EngineName:
    return engine_for_launch_method(launch_method)  # type: ignore[return-value]


def _strategy_apply_result(
    status: str,
    *,
    profile_key: str = "",
    strategy_id: str = "",
    should_reload: bool = False,
    message: str = "",
    change_kind: str = "",
    list_structure_changed: bool = False,
    profile_payload_changed: bool = False,
    profile_list_item_changed: bool = False,
    summary_changed: bool = False,
    runtime_apply_needed: bool = False,
) -> StrategyApplyResult:
    clean_status = str(status or "").strip()
    clean_change_kind = str(change_kind or "").strip()
    if not clean_change_kind:
        clean_change_kind = "reload" if should_reload else "unchanged"
    return StrategyApplyResult(
        status=clean_status,
        profile_key=str(profile_key or "").strip(),
        strategy_id=str(strategy_id or "").strip(),
        should_reload=bool(should_reload),
        message=str(message or "").strip(),
        change_kind=clean_change_kind,
        list_structure_changed=bool(list_structure_changed),
        profile_payload_changed=bool(profile_payload_changed),
        profile_list_item_changed=bool(profile_list_item_changed),
        summary_changed=bool(summary_changed),
        runtime_apply_needed=bool(runtime_apply_needed),
    )


@dataclass(frozen=True)
class _ProfileFolderInfo:
    key: str
    name: str
    position: int | None
    rank: int
    collapsed: bool


class _ProfileOrderViewAdapter:
    """Позиции/папки для item-ов из единого резолвера порядка.

    Без view (путь `list_preset_order_profiles`) папка определяется
    классификацией по дефолтам — как и раньше, порядок там задаёт
    profile_index, а не папки.
    """

    def __init__(self, view=None) -> None:
        self._view = view
        self._rank_by_folder = (
            {key: rank for rank, key in enumerate(view.folder_keys)} if view is not None else {}
        )

    def folder_for(self, profile: Profile) -> _ProfileFolderInfo:
        view = self._view
        persistent_key = str(getattr(profile, "persistent_key", "") or "").strip()
        if view is not None and persistent_key in view.folder_by_item:
            folder_key = view.folder_by_item[persistent_key]
            return _ProfileFolderInfo(
                key=folder_key,
                name=str(view.folder_names.get(folder_key) or "Общие"),
                position=view.position_by_item.get(persistent_key),
                rank=self._rank_by_folder.get(folder_key, 10_000),
                collapsed=bool(view.collapsed.get(folder_key, False)),
            )
        from folders.defaults import build_default_profile_folders, classify_profile_folder

        parts = [
            str(getattr(profile, "display_name", "") or ""),
            str(getattr(profile, "name", "") or ""),
            persistent_key,
        ]
        try:
            parts.extend(str(line or "") for line in profile.match.all_lines())
        except Exception:
            hidden_error()
        folder_key = classify_profile_folder(" ".join(parts))
        folders = build_default_profile_folders().get("folders", {})
        folder = folders.get(folder_key) if isinstance(folders, dict) else None
        if not isinstance(folder, dict):
            folder_key = "common"
            folder = folders.get(folder_key, {}) if isinstance(folders, dict) else {}
        try:
            rank = int(folder.get("order"))
        except Exception:
            hidden_error()
            rank = 10_000
        return _ProfileFolderInfo(
            key=folder_key,
            name=str(folder.get("name") or "Общие"),
            position=None,
            rank=rank,
            collapsed=False,
        )


_EMPTY_ORDER_VIEW = _ProfileOrderViewAdapter(None)


def _profile_folder_state_revision(folder_state: dict[str, Any]) -> tuple[object, ...]:
    folders = folder_state.get("folders", {}) if isinstance(folder_state, dict) else {}
    items = folder_state.get("items", {}) if isinstance(folder_state, dict) else {}
    folder_rows: list[tuple[object, ...]] = []
    if isinstance(folders, dict):
        for key, folder in sorted(folders.items()):
            if not isinstance(folder, dict):
                continue
            folder_rows.append((
                str(key),
                str(folder.get("name") or ""),
                folder.get("order"),
                bool(folder.get("collapsed", False)),
            ))
    item_rows: list[tuple[object, ...]] = []
    if isinstance(items, dict):
        for key, meta in sorted(items.items()):
            if not isinstance(meta, dict):
                continue
            item_rows.append((
                str(key),
                str(meta.get("folder_key") or ""),
                meta.get("order"),
            ))
    return tuple(folder_rows), tuple(item_rows)


def _expect_profile(profile_index: int, check):
    """Ожидание к профилю по индексу в перечитанном пресете."""

    def _expect(stored: Preset) -> str:
        profiles = tuple(getattr(stored, "profiles", ()) or ())
        if not (0 <= int(profile_index) < len(profiles)):
            return f"profile_missing_after_write: index={profile_index}"
        return str(check(profiles[int(profile_index)]) or "")

    return _expect


def _expect_strategy_lines(profile_index: int, strategy_lines, *, whole_strategy_lines=None):
    """Ожидание: стратегия профиля равна выбранной.

    ``whole_strategy_lines`` — стратегия записана целиком (составная или
    обычная поверх составной): сверяются все строки стратегии, кроме
    диапазонов profile-а. Иначе сверяются строки ``--lua-desync``.
    """
    requested = tuple(str(line or "").strip() for line in strategy_lines or () if str(line or "").strip())

    def _check(profile: Profile) -> str:
        if whole_strategy_lines is not None:
            expected = composite_identity(strategy_shape(whole_strategy_lines).body_lines)
            actual = composite_identity(profile_strategy_shape(profile).body_lines)
        else:
            expected = strategy_identity_lines(profile, requested)
            actual = strategy_identity_lines(
                profile,
                [segment.text for segment in profile.segments if segment.kind == "strategy"],
            )
        if actual == expected:
            return ""
        return f"strategy_mismatch_after_write: expected={list(expected)} actual={list(actual)}"

    return _expect_profile(profile_index, _check)


def _expect_blobs_declared(names):
    """Ожидание: в перечитанном пресете объявлены все дописанные фейки."""
    wanted = {str(name) for name in names or ()}

    def _expect(stored: Preset) -> str:
        from .preset_blob_declarations import declared_blob_names

        missing = sorted(wanted - declared_blob_names(serialize_preset(stored)))
        return f"blob_missing_after_write: {missing}" if missing else ""

    return _expect


def _expect_profile_enabled(profile_index: int, enabled: bool):
    def _check(profile: Profile) -> str:
        if bool(profile.enabled) == bool(enabled):
            return ""
        return f"enabled_mismatch_after_write: expected={bool(enabled)} actual={bool(profile.enabled)}"

    return _expect_profile(profile_index, _check)


def _expect_editable_settings(profile_index: int, settings: EditableProfileSettings):
    def _check(profile: Profile) -> str:
        actual = read_editable_profile_settings(profile)
        if (
            actual.filter_kind == settings.filter_kind
            and actual.filter_value == settings.filter_value
            and actual.filter_role == settings.filter_role
            and actual.in_range == settings.in_range
            and actual.out_range == settings.out_range
        ):
            return ""
        return f"settings_mismatch_after_write: expected={settings} actual={actual}"

    return _expect_profile(profile_index, _check)


def _expect_profile_raw_text(profile_index: int, raw_text: str):
    expected = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    def _check(profile: Profile) -> str:
        actual = profile_raw_text(profile)
        if actual == expected:
            return ""
        return "raw_text_mismatch_after_write"

    return _expect_profile(profile_index, _check)


def _is_builtin_preset_manifest(manifest) -> bool:
    for attribute in ("storage_scope", "kind"):
        if str(getattr(manifest, attribute, "") or "").strip().lower() == "builtin":
            return True
    return False


def _profile_created_from_user_profile(profile: Profile, row: dict[str, str]) -> bool:
    wanted_name = str(row.get("name") or "").strip().casefold()
    if not wanted_name or str(profile.name or "").strip().casefold() != wanted_name:
        return False
    own_lists = {_list_file_key(row.get("hostlist", "")), _list_file_key(row.get("ipset", ""))} - {""}
    values = [
        part
        for line in (*profile.match.hostlist_lines, *profile.match.ipset_lines)
        for part in str(line or "").partition("=")[2].split(",")
        if part.strip()
    ]
    return bool(values) and all(_list_file_key(value) in own_lists for value in values)


def _list_file_key(value: str) -> str:
    clean = str(value or "").strip().strip('"').strip("'").lstrip("@").replace("\\", "/")
    return clean.rsplit("/", 1)[-1].lower()


def _profile_status_name(*, in_preset: bool, enabled: bool, strategy_name: str) -> str:
    if not in_preset:
        return "Не добавлен"
    if not enabled:
        return "Выключен"
    return str(strategy_name or "").strip() or "Стратегия не выбрана"


def _programs_payload_fields(preset: Preset, profile: Profile) -> dict[str, object]:
    """Поле «Программы» страницы профиля: что сейчас в пресете (``profile.program_lists``)."""
    from .program_lists import read_profile_programs

    if profile.engine != ENGINE_WINWS2:
        return {}
    current = read_profile_programs(preset, profile)
    return {
        "programs": current.programs,
        "programs_negated": current.negated,
        "programs_list_name": current.list_name,
        "programs_shared_with": current.shared_with,
        "programs_from_file": current.from_file,
    }


def _user_profile_id_from_template_key(template_key: str) -> str:
    key = str(template_key or "").strip()
    if key.startswith("template:user:"):
        return key.split("template:user:", 1)[1].strip()
    if key.startswith("user:"):
        return key.split("user:", 1)[1].strip()
    return ""


