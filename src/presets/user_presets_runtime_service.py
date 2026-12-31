from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
import time
import weakref

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal

from log.log import log
from presets.icon_color import normalize_preset_icon_color
from core.background.latest_value_worker_state import LatestValueWorkerState
from core.background.one_shot_worker_runtime import OneShotWorkerRuntime
from app.performance_metrics import log_ui_timing_since
from core.background.queued_worker_state import QueuedWorkerState
from utils.hidden_errors import hidden_error


def _log_user_presets_timing(label: str, started_at: float, *, extra: str = "") -> None:
    log_ui_timing_since(
        "feature",
        "user_presets",
        label,
        started_at,
        extra=extra,
        important=True,
    )


@dataclass(slots=True)
class UserPresetsRuntimeAdapter:
    bulk_reset_running: Callable[[], bool]
    read_single_metadata: Callable[[str], tuple[str, dict[str, object]] | None]
    selected_source_file_name: Callable[[], str]
    presets_dir: Callable[[], Path]
    cached_metadata: Callable[[], dict[str, dict[str, object]] | None]
    load_all_metadata: Callable[[], dict[str, dict[str, object]]]
    load_folder_state: Callable[[], dict[str, Any]]
    build_rows_plan: Callable[..., object]
    apply_rows_plan: Callable[[object, float | None], None]


# Больше этого числа затронутых файлов за один батч событий — точечные
# обновления теряют смысл, дешевле одна полная перезагрузка списка.
_WATCH_EVENTS_FULL_RELOAD_THRESHOLD = 8


class UserPresetsMetadataLoadWorker(QThread):
    loaded = pyqtSignal(int, dict, dict, float)
    failed = pyqtSignal(int, str)

    def __init__(
        self,
        request_id: int,
        load_all_metadata: Callable[[], dict[str, dict[str, object]]],
        load_folder_state: Callable[[], dict[str, Any]],
        parent=None,
    ):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._load_all_metadata = load_all_metadata
        self._load_folder_state = load_folder_state

    def run(self) -> None:
        import time

        started_at = time.perf_counter()
        try:
            all_presets = dict(self._load_all_metadata())
            folder_state = dict(self._load_folder_state() or {})
            _log_user_presets_timing(
                "user_presets.metadata.read",
                started_at,
                extra=f"{len(all_presets)} presets",
            )
        except Exception as exc:
            self.failed.emit(self._request_id, str(exc))
            return
        self.loaded.emit(self._request_id, all_presets, folder_state, started_at)


class UserPresetsSingleMetadataWorker(QThread):
    loaded = pyqtSignal(int, str, object)
    failed = pyqtSignal(int, str, str)

    def __init__(
        self,
        request_id: int,
        file_name: str,
        read_single_metadata: Callable[[str], tuple[str, dict[str, object]] | None],
        parent=None,
    ):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._file_name = str(file_name or "").strip()
        self._read_single_metadata = read_single_metadata

    def run(self) -> None:
        try:
            refreshed = self._read_single_metadata(self._file_name)
        except Exception as exc:
            self.failed.emit(self._request_id, self._file_name, str(exc))
            return
        self.loaded.emit(self._request_id, self._file_name, refreshed)


class UserPresetsRowsPlanWorker(QThread):
    loaded = pyqtSignal(int, object, object)
    failed = pyqtSignal(int, str)

    def __init__(
        self,
        request_id: int,
        build_rows_plan,
        *,
        all_presets: dict[str, dict[str, object]],
        query: str,
        selected_source_file_name: Callable[[], str],
        language: str,
        folder_state: dict[str, Any] | None = None,
        started_at: float | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._build_rows_plan = build_rows_plan
        self._all_presets = dict(all_presets or {})
        self._query = str(query or "")
        self._selected_source_file_name = selected_source_file_name
        self._language = str(language or "")
        self._folder_state = dict(folder_state or {})
        self._started_at = started_at

    def run(self) -> None:
        started_at = time.perf_counter()
        try:
            active_file_name = str(self._selected_source_file_name() or "").strip()
            plan = self._build_rows_plan(
                all_presets=self._all_presets,
                query=self._query,
                active_file_name=active_file_name,
                language=self._language,
                folder_state=self._folder_state,
            )
            _log_user_presets_timing(
                "user_presets.rows_plan.build",
                started_at,
                extra=f"{len(self._all_presets)} presets",
            )
        except Exception as exc:
            self.failed.emit(self._request_id, str(exc))
            return
        self.loaded.emit(self._request_id, plan, self._started_at)


class UserPresetsDirDiffWorker(QThread):
    """Считает diff каталога пресетов для fallback-режима QFileSystemWatcher.

    QFSW сообщает только «каталог изменился» без имён, поэтому воркер сверяет
    scandir-снапшот (имя → (mtime_ns, size)) с предыдущим и возвращает список
    изменённых имён. Результат: (snapshot, changed_names, is_initial).
    """

    loaded = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(
        self,
        request_id: int,
        *,
        presets_dir: Path,
        previous_snapshot: dict[str, tuple[int, int]] | None,
        parent=None,
    ):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._presets_dir = Path(presets_dir)
        self._previous_snapshot = dict(previous_snapshot) if previous_snapshot is not None else None

    def run(self) -> None:
        import os

        try:
            snapshot: dict[str, tuple[int, int]] = {}
            try:
                with os.scandir(self._presets_dir) as scanner:
                    for entry in scanner:
                        if not entry.is_file() or not entry.name.lower().endswith(".txt"):
                            continue
                        try:
                            stat_result = entry.stat()
                            snapshot[entry.name] = (
                                int(getattr(stat_result, "st_mtime_ns", 0) or 0),
                                int(getattr(stat_result, "st_size", 0) or 0),
                            )
                        except Exception:
                            hidden_error()
                            snapshot[entry.name] = (0, 0)
            except FileNotFoundError:
                snapshot = {}

            previous = self._previous_snapshot
            if previous is None:
                changed_names: list[str] = []
            else:
                changed_names = sorted(
                    (set(snapshot) ^ set(previous))
                    | {
                        name
                        for name in set(snapshot) & set(previous)
                        if snapshot[name] != previous[name]
                    }
                )
        except Exception as exc:
            self.failed.emit(self._request_id, str(exc))
            return
        self.loaded.emit(self._request_id, (snapshot, changed_names, self._previous_snapshot is None))


class UserPresetsRuntimeService:
    def __init__(self, *, scope_key: str = "") -> None:
        self._scope_key = str(scope_key or "").strip()
        self._ui_dirty = True
        self._cached_presets_metadata: dict[str, dict[str, object]] = {}
        self._cached_folder_state: dict[str, Any] | None = None
        self._file_watcher = None
        self._watcher_active = False
        self._watcher_reload_timer = None
        self._attached_page_ref = None
        self._attached_adapter: UserPresetsRuntimeAdapter | None = None
        self._metadata_load_request_id = 0
        self._metadata_load_runtime = OneShotWorkerRuntime()
        self._metadata_load_state = LatestValueWorkerState(self._metadata_load_runtime, empty_value=None)
        self._single_metadata_request_id = 0
        self._single_metadata_runtime = OneShotWorkerRuntime()
        self._single_metadata_state = QueuedWorkerState[str](self._single_metadata_runtime)
        self._rows_plan_request_id = 0
        self._rows_plan_runtime = OneShotWorkerRuntime()
        self._rows_plan_state = LatestValueWorkerState(self._rows_plan_runtime, empty_value=None, pending=None)
        self._rows_plan_apply_scheduled = False
        self._pending_rows_plan_apply: tuple[object, float | None, object] | None = None
        self._current_preset_index_scheduled = False
        self._pending_current_preset_index: tuple[str, object] | None = None
        self._watcher_mode = ""
        self._native_watcher = None
        self._watch_flush_timer = None
        self._pending_watch_event_names: set[str] = set()
        self._pending_watch_overflow = False
        self._user_dir_snapshot: dict[str, tuple[int, int]] | None = None
        self._dir_diff_request_id = 0
        self._dir_diff_runtime = OneShotWorkerRuntime()
        self._dir_diff_state = LatestValueWorkerState(self._dir_diff_runtime, empty_value=None, pending=None)

    def is_ui_dirty(self) -> bool:
        return bool(self._ui_dirty)

    def set_ui_dirty(self, value: bool) -> None:
        self._ui_dirty = bool(value)

    def cached_presets_metadata(self) -> dict[str, dict[str, object]]:
        return self._cached_presets_metadata

    def cached_folder_state(self) -> dict[str, Any] | None:
        return dict(self._cached_folder_state) if self._cached_folder_state is not None else None

    def update_cached_folder_state(self, folder_state: dict[str, Any] | None) -> None:
        if isinstance(folder_state, dict):
            self._cached_folder_state = dict(folder_state)

    @staticmethod
    def _make_page_ref(page):
        try:
            return weakref.ref(page)
        except TypeError:
            return lambda: page

    def _resolve_page(self, page=None):
        if page is not None:
            return page
        try:
            if self._attached_page_ref is not None:
                resolved = self._attached_page_ref()
                if resolved is not None:
                    return resolved
        except Exception:
            hidden_error()
        raise RuntimeError("user presets page is not attached")

    def _resolve_adapter(self, adapter: UserPresetsRuntimeAdapter | None = None) -> UserPresetsRuntimeAdapter:
        if adapter is not None:
            return adapter
        attached = self._attached_adapter
        if attached is not None:
            return attached
        raise RuntimeError("user presets runtime adapter is not attached")

    def attach_page(self, page, adapter: UserPresetsRuntimeAdapter) -> None:
        current_page = None
        try:
            if self._attached_page_ref is not None:
                current_page = self._attached_page_ref()
        except Exception:
            hidden_error()
            current_page = None

        self._attached_adapter = adapter
        if current_page is page and self._watcher_reload_timer is not None and self._watch_flush_timer is not None:
            return
        self._attached_page_ref = self._make_page_ref(page)
        try:
            from PyQt6.QtCore import QTimer

            timer = QTimer(page)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda p=page: self.reload_presets_from_watcher(p))
            self._watcher_reload_timer = timer
        except Exception:
            hidden_error()
            self._watcher_reload_timer = None
        try:
            from PyQt6.QtCore import QTimer

            flush_timer = QTimer(page)
            flush_timer.setSingleShot(True)
            flush_timer.timeout.connect(lambda p=page: self._flush_pending_watch_events(p))
            self._watch_flush_timer = flush_timer
        except Exception:
            hidden_error()
            self._watch_flush_timer = None

    def on_store_changed(self, page=None) -> None:
        page = self._resolve_page(page)
        _ = self._resolve_adapter()
        self.mark_presets_structure_changed(page)

    def mark_presets_structure_changed(self, page=None) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        self._ui_dirty = True
        if adapter.bulk_reset_running():
            return
        if page.isVisible():
            self.schedule_presets_reload(page, 0)

    def on_ui_state_changed(self, _state, changed_fields: frozenset[str], page=None) -> None:
        if "preset_structure_revision" in changed_fields:
            self.mark_presets_structure_changed(page)

    def on_store_content_changed(self, file_name: str, page=None) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        if adapter.bulk_reset_running():
            return

        self._request_single_metadata_refresh(file_name, page)

    def _request_single_metadata_refresh(self, file_name: str, page=None) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        normalized_file_name = str(file_name or "").strip()
        if not normalized_file_name:
            return

        state = self._single_metadata_state_obj()
        if state.is_busy():
            self._queue_single_metadata_refresh(normalized_file_name)
            return

        self._start_single_metadata_refresh_worker(normalized_file_name, page)

    def _queue_single_metadata_refresh(self, file_name: str) -> None:
        normalized_file_name = str(file_name or "").strip()
        if not normalized_file_name:
            return
        state = self._single_metadata_state_obj()
        if normalized_file_name not in state.pending:
            state.pending.append(normalized_file_name)

    def _start_single_metadata_refresh_worker(self, file_name: str, page=None) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        normalized_file_name = str(file_name or "").strip()
        if not normalized_file_name:
            return

        def bind_worker(worker) -> None:
            worker.loaded.connect(
                lambda rid, changed_file_name, refreshed, p=page: self._on_single_metadata_loaded(
                    rid,
                    changed_file_name,
                    refreshed,
                    p,
                )
            )
            worker.failed.connect(
                lambda rid, changed_file_name, error, p=page: self._on_single_metadata_failed(
                    rid,
                    changed_file_name,
                    error,
                    p,
                )
            )

        request_id, _worker = self._single_metadata_runtime.start_qthread_worker(
            worker_factory=lambda request_id: UserPresetsSingleMetadataWorker(
                request_id,
                normalized_file_name,
                adapter.read_single_metadata,
                page,
            ),
            bind_worker=bind_worker,
            on_finished=lambda worker, p=page: self._on_single_metadata_worker_finished(worker, p),
        )
        self._single_metadata_request_id = request_id

    def _on_single_metadata_loaded(self, request_id: int, file_name: str, refreshed, page=None) -> None:
        if request_id != self._single_metadata_request_id:
            return
        if str(file_name or "").strip() in self._single_metadata_state_obj().pending:
            return
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        if refreshed is None:
            # Файл исчез из обеих папок (user и builtin) — точечное удаление
            # строки, полная перезагрузка только если модель его не знает.
            if self.remove_deleted_preset_locally(file_name, page):
                return
            self._ui_dirty = True
            if page.isVisible():
                self.schedule_presets_reload(page, 0)
            return

        normalized_file_name, metadata = refreshed
        metadata = dict(metadata or {})
        had_cached_metadata = normalized_file_name in self._cached_presets_metadata
        previous_metadata = dict(self._cached_presets_metadata.get(normalized_file_name) or {})
        if had_cached_metadata and previous_metadata == metadata:
            return
        self._cached_presets_metadata[normalized_file_name] = metadata
        if page.isVisible():
            if self.try_apply_single_preset_metadata_update(
                normalized_file_name,
                previous_metadata=previous_metadata,
                next_metadata=metadata,
                page=page,
            ):
                return
            self.refresh_presets_view_from_cache(page)
        else:
            self._ui_dirty = True

    def _on_single_metadata_failed(self, request_id: int, file_name: str, error: str, page=None) -> None:
        if request_id != self._single_metadata_request_id:
            return
        if str(file_name or "").strip() in self._single_metadata_state_obj().pending:
            return
        page = self._resolve_page(page)
        self._ui_dirty = True
        log(f"Ошибка обновления metadata preset-а {file_name}: {error}", "ERROR")
        if page.isVisible():
            self.schedule_presets_reload(page, 0)

    def _on_single_metadata_worker_finished(self, worker: UserPresetsSingleMetadataWorker, page=None) -> None:
        self._single_metadata_state_obj().schedule_next_after_finish(
            worker,
            is_current_worker_finish=lambda _runtime, finished_worker: self._is_current_worker_finish(
                finished_worker,
                "_single_metadata_request_id",
            ),
            single_shot=self._single_shot_or_run,
            start=lambda file_name: self._request_single_metadata_refresh(str(file_name or ""), page),
            queue_item=lambda file_name: self._queue_single_metadata_refresh(str(file_name or "")) or True,
            is_cleanup_in_progress=lambda: False,
        )

    def _schedule_single_metadata_refresh(self, page=None) -> None:
        state = self._single_metadata_state_obj()
        if state.start_scheduled:
            return
        state.start_scheduled = True
        try:
            QTimer.singleShot(0, lambda p=page: self._run_scheduled_single_metadata_refresh(p))
        except Exception:
            hidden_error()
            self._run_scheduled_single_metadata_refresh(page)

    def _run_scheduled_single_metadata_refresh(self, page=None) -> None:
        state = self._single_metadata_state_obj()
        state.start_scheduled = False
        if not state.has_pending():
            return
        pending_file_name = state.pop_next()
        self._request_single_metadata_refresh(pending_file_name, page)

    def _single_metadata_state_obj(self) -> QueuedWorkerState[str]:
        state = self.__dict__.get("_single_metadata_state")
        if state is None:
            runtime = self.__dict__.get("_single_metadata_runtime")
            if runtime is None:
                runtime = OneShotWorkerRuntime()
                self._single_metadata_runtime = runtime
            state = QueuedWorkerState[str](runtime)
            self._single_metadata_state = state
        return state

    @property
    def _single_metadata_pending(self):
        return self._single_metadata_state_obj().pending

    @_single_metadata_pending.setter
    def _single_metadata_pending(self, value) -> None:
        self._single_metadata_state_obj().pending = list(value or [])

    @property
    def _single_metadata_start_scheduled(self) -> bool:
        return bool(self._single_metadata_state_obj().start_scheduled)

    @_single_metadata_start_scheduled.setter
    def _single_metadata_start_scheduled(self, value: bool) -> None:
        self._single_metadata_state_obj().start_scheduled = bool(value)

    def current_search_query(self, page=None) -> str:
        page = self._resolve_page(page)
        try:
            if page._preset_search_input is not None:
                return str(page._preset_search_input.text() or "").strip().lower()
        except Exception:
            hidden_error()
        return ""

    def capture_presets_view_state(self, page=None) -> dict[str, object]:
        page = self._resolve_page(page)
        state = {
            "current_file_name": "",
            "scroll_value": 0,
        }
        try:
            current_index = page.presets_list.currentIndex()
            if current_index.isValid():
                file_role = getattr(type(page._presets_model), "FileNameRole", None)
                if file_role is not None:
                    state["current_file_name"] = str(current_index.data(file_role) or "")
        except Exception:
            hidden_error()
        try:
            scrollbar = page.presets_list.verticalScrollBar()
            if scrollbar is not None:
                state["scroll_value"] = int(scrollbar.value())
        except Exception:
            hidden_error()
        return state

    def restore_presets_view_state(self, state: dict[str, object], page=None) -> None:
        page = self._resolve_page(page)
        target_file_name = str((state or {}).get("current_file_name") or "").strip()
        if target_file_name:
            self.set_current_preset_index(target_file_name, page=page)
        try:
            scrollbar = page.presets_list.verticalScrollBar()
            if scrollbar is not None:
                scroll_value = int((state or {}).get("scroll_value") or 0)
                if int(scrollbar.value()) != scroll_value:
                    scrollbar.setValue(scroll_value)
        except Exception:
            hidden_error()

    def set_current_preset_index(
        self,
        file_name: str,
        *,
        page=None,
    ) -> None:
        page = self._resolve_page(page)
        if page._presets_model is None or not hasattr(page, "presets_list"):
            return

        preset_file_name = str(file_name or "").strip()
        if not preset_file_name:
            return

        row = page._presets_model.find_preset_row(preset_file_name)
        if row < 0:
            return
        index = page._presets_model.index(row, 0)
        if index.isValid():
            try:
                if page.presets_list.currentIndex() == index:
                    return
            except Exception:
                hidden_error()
            page.presets_list.setCurrentIndex(index)

    def schedule_current_preset_index(
        self,
        file_name: str,
        *,
        page=None,
    ) -> None:
        page = self._resolve_page(page)
        self._pending_current_preset_index = (str(file_name or "").strip(), page)
        if self.__dict__.get("_current_preset_index_scheduled", False):
            return
        self._current_preset_index_scheduled = True
        try:
            QTimer.singleShot(0, self._run_scheduled_current_preset_index)
        except Exception:
            hidden_error()
            self._run_scheduled_current_preset_index()

    def _run_scheduled_current_preset_index(self) -> None:
        pending = self.__dict__.get("_pending_current_preset_index")
        self._pending_current_preset_index = None
        self._current_preset_index_scheduled = False
        if pending is None:
            return
        file_name, page = pending
        self.set_current_preset_index(file_name, page=page)

    def apply_active_preset_marker_for_file(
        self,
        file_name: str,
        *,
        page=None,
    ) -> bool:
        page = self._resolve_page(page)
        if page._presets_model is None:
            return False
        changed = page._presets_model.set_active_preset(
            str(file_name or "").strip(),
        )
        if changed and hasattr(page, "presets_list"):
            self.schedule_current_preset_index(
                file_name,
                page=page,
            )
        return changed

    def active_preset_file_name(self, page=None) -> str:
        page = self._resolve_page(page)
        model = getattr(page, "_presets_model", None)
        getter = getattr(model, "active_preset_file_name", None)
        if not callable(getter):
            return ""
        try:
            return str(getter() or "").strip()
        except Exception:
            hidden_error()
            return ""

    def ensure_preset_list_current_index(self, page=None) -> None:
        page = self._resolve_page(page)
        if page._presets_model is None:
            return
        current = page.presets_list.currentIndex()
        model_type = type(page._presets_model)
        kind_role = getattr(model_type, "KindRole", None)
        if current.isValid() and str(current.data(kind_role) or "") == "preset":
            return
        first_preset_row = getattr(page._presets_model, "first_preset_row", None)
        if not callable(first_preset_row):
            return
        try:
            row = int(first_preset_row())
        except (TypeError, ValueError):
            return
        if row < 0:
            return
        index = page._presets_model.index(row, 0)
        if index.isValid():
            page.presets_list.setCurrentIndex(index)

    def try_apply_single_preset_metadata_update(
        self,
        normalized_file_name: str,
        *,
        previous_metadata: dict[str, object],
        next_metadata: dict[str, object],
        page=None,
    ) -> bool:
        page = self._resolve_page(page)
        model = page._presets_model
        if model is None or model.find_preset_row(normalized_file_name) < 0:
            return False

        previous_display_name = str(previous_metadata.get("display_name") or normalized_file_name).strip()
        next_display_name = str(next_metadata.get("display_name") or normalized_file_name).strip()
        if previous_display_name != next_display_name:
            return False

        query = self.current_search_query(page)
        if query and query not in next_display_name.lower():
            return False

        active_file_name = self.active_preset_file_name(page)
        return model.update_preset_row(
            normalized_file_name,
            name=next_display_name,
            description=str(next_metadata.get("description") or ""),
            date=str(next_metadata.get("modified_display") or ""),
            is_active=bool(normalized_file_name and normalized_file_name == active_file_name),
            is_builtin=bool(next_metadata.get("is_builtin", False)),
            can_reset_to_builtin=bool(next_metadata.get("can_reset_to_builtin", False)),
            icon_color=normalize_preset_icon_color(str(next_metadata.get("icon_color") or "")),
        )

    def on_store_switched(self, name: str, page=None) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        if adapter.bulk_reset_running():
            return
        switched_file_name = str(name or "").strip()
        marker_changed = (
            self.apply_active_preset_marker_for_file(switched_file_name, page=page)
            if switched_file_name
            else False
        )
        if marker_changed and not self._ui_dirty:
            return
        if not self._ui_dirty and self._cached_presets_metadata and not marker_changed:
            return
        self._ui_dirty = True
        if page.isVisible():
            self.schedule_presets_reload(page)

    def start_watching_presets(self, page=None) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        try:
            if self._watcher_active:
                return

            presets_dir = adapter.presets_dir()
            if self._start_native_watcher(page, presets_dir):
                self._watcher_mode = "native"
                self._watcher_active = True
                self._watcher_directory_prepare_requested = False
                return
            self._start_fallback_watcher(page, presets_dir)
        except Exception as e:
            log(f"Ошибка запуска мониторинга пресетов: {e}", "DEBUG")

    def _start_native_watcher(self, page, presets_dir) -> bool:
        try:
            from presets.native_dir_watcher import NativePresetsDirWatcher
        except Exception:
            hidden_error()
            return False
        try:
            watcher = NativePresetsDirWatcher(presets_dir, page)
            # Сигналы приходят из потока слежения, а обработчики запускают
            # таймер Qt: доставка в поток окна задана явно, а не выводится
            # библиотекой из вида слота.
            queued = Qt.ConnectionType.QueuedConnection
            watcher.events.connect(lambda events, p=page: self._on_native_watch_events(events, p), queued)
            watcher.overflowed.connect(lambda p=page: self._on_native_watch_overflowed(p), queued)
            watcher.failed.connect(lambda error, p=page: self._on_native_watch_failed(error, p), queued)
            if not watcher.start_watching():
                watcher.deleteLater()
                return False
        except Exception:
            hidden_error()
            return False
        self._native_watcher = watcher
        return True

    def _start_fallback_watcher(self, page, presets_dir) -> None:
        # QFSW сообщает только «каталог изменился» — имена изменённых файлов
        # восстанавливает UserPresetsDirDiffWorker по scandir-снапшоту.
        if not self._file_watcher:
            from PyQt6.QtCore import QFileSystemWatcher

            watcher = QFileSystemWatcher(page)
            watcher.directoryChanged.connect(
                lambda path: self.on_presets_dir_changed(path)
            )
            self._file_watcher = watcher

        dir_path = str(presets_dir)
        directory_watched = True
        if dir_path not in self._file_watcher.directories():
            directory_watched = bool(self._file_watcher.addPath(dir_path))
        if not directory_watched:
            self._ui_dirty = True
            if (
                not self.__dict__.get("_watcher_directory_prepare_requested", False)
                and not self.__dict__.get("_watcher_directory_prepare_retry_from_metadata", False)
            ):
                self._watcher_directory_prepare_requested = True
                self.load_presets(page)
            return

        self._watcher_directory_prepare_requested = False
        self._user_dir_snapshot = None
        self._watcher_mode = "qfsw"
        self._watcher_active = True

    def stop_watching_presets(self, page=None) -> None:
        _ = self._resolve_page(page)
        try:
            self._stop_metadata_workers()
            self._pending_watch_event_names = set()
            self._pending_watch_overflow = False
            flush_timer = self._watch_flush_timer
            if flush_timer is not None:
                flush_timer.stop()
            native_watcher = self._native_watcher
            self._native_watcher = None
            if native_watcher is not None:
                try:
                    native_watcher.stop_watching()
                    native_watcher.deleteLater()
                except Exception:
                    hidden_error()
            if not self._watcher_active:
                timer = self._watcher_reload_timer
                if timer is not None:
                    timer.stop()
                self._ui_dirty = True
                return
            timer = self._watcher_reload_timer
            if timer is not None:
                timer.stop()
            if self._file_watcher:
                directories = self._file_watcher.directories()
                files = self._file_watcher.files()
                if directories:
                    self._file_watcher.removePaths(directories)
                if files:
                    self._file_watcher.removePaths(files)
            self._watcher_active = False
            self._watcher_mode = ""
            self._ui_dirty = True
        except Exception as e:
            log(f"Ошибка остановки мониторинга пресетов: {e}", "DEBUG")

    def _on_native_watch_events(self, events, page=None) -> None:
        page = self._resolve_page(page)
        try:
            for _action, name in list(events or []):
                file_name = str(name or "").strip()
                if not file_name.lower().endswith(".txt"):
                    continue
                if "\\" in file_name or "/" in file_name:
                    continue
                self._pending_watch_event_names.add(file_name)
            if self._pending_watch_event_names or self._pending_watch_overflow:
                self._restart_watch_flush_timer(page)
        except Exception as e:
            log(f"Ошибка обработки событий каталога пресетов: {e}", "DEBUG")

    def _on_native_watch_overflowed(self, page=None) -> None:
        page = self._resolve_page(page)
        self._pending_watch_overflow = True
        self._restart_watch_flush_timer(page)

    def _on_native_watch_failed(self, error: str, page=None) -> None:
        page = self._resolve_page(page)
        log(f"Нативный мониторинг пресетов недоступен ({error}), переключаюсь на QFileSystemWatcher", "DEBUG")
        watcher = self._native_watcher
        self._native_watcher = None
        if watcher is not None:
            try:
                watcher.deleteLater()
            except Exception:
                hidden_error()
        self._watcher_active = False
        self._watcher_mode = ""
        try:
            adapter = self._resolve_adapter()
            self._start_fallback_watcher(page, adapter.presets_dir())
        except Exception as e:
            log(f"Ошибка запуска fallback-мониторинга пресетов: {e}", "DEBUG")
        # Между падением и fallback-ом события могли потеряться.
        self._ui_dirty = True
        self.schedule_presets_reload(page, 0)

    def _restart_watch_flush_timer(self, page=None, delay_ms: int = 300) -> None:
        page = self._resolve_page(page)
        try:
            if self._watch_flush_timer is None:
                self.attach_page(page, self._resolve_adapter())
            if self._watch_flush_timer is None:
                raise RuntimeError("watch flush timer not initialized")
            self._watch_flush_timer.stop()
            self._watch_flush_timer.start(delay_ms)
        except Exception as e:
            log(f"Ошибка планирования обработки событий пресетов: {e}", "DEBUG")

    def _flush_pending_watch_events(self, page=None) -> None:
        page = self._resolve_page(page)
        overflow = bool(self._pending_watch_overflow)
        names = set(self._pending_watch_event_names)
        self._pending_watch_overflow = False
        self._pending_watch_event_names = set()
        if self._watcher_mode == "qfsw":
            self._request_user_dir_diff(page)
            return
        self._apply_watch_event_names(names, overflow=overflow, page=page)

    def _apply_watch_event_names(self, names: set[str], *, overflow: bool, page=None) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        if adapter.bulk_reset_running():
            self._ui_dirty = True
            return
        if overflow or len(names) > _WATCH_EVENTS_FULL_RELOAD_THRESHOLD:
            log(
                f"Изменений пресетов слишком много (overflow={overflow}, файлов={len(names)}) — полная перезагрузка",
                "DEBUG",
            )
            self._ui_dirty = True
            self.schedule_presets_reload(page, 0)
            return
        for file_name in sorted(names):
            self._request_single_metadata_refresh(file_name, page)

    def _request_user_dir_diff(self, page=None) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        state = self._dir_diff_state_obj()
        if state.is_busy():
            state.pending = page
            return

        presets_dir = adapter.presets_dir()

        def bind_worker(worker) -> None:
            worker.loaded.connect(lambda rid, result, p=page: self._on_user_dir_diff_loaded(rid, result, p))
            worker.failed.connect(lambda rid, error, p=page: self._on_user_dir_diff_failed(rid, error, p))

        request_id, _worker = self._dir_diff_runtime.start_qthread_worker(
            worker_factory=lambda request_id: UserPresetsDirDiffWorker(
                request_id,
                presets_dir=presets_dir,
                previous_snapshot=self._user_dir_snapshot,
                parent=page,
            ),
            bind_worker=bind_worker,
            on_finished=self._on_user_dir_diff_worker_finished,
        )
        self._dir_diff_request_id = request_id

    def _on_user_dir_diff_loaded(self, request_id: int, result, page=None) -> None:
        if request_id != self._dir_diff_request_id:
            return
        if self._dir_diff_state_obj().has_pending():
            return
        page = self._resolve_page(page)
        snapshot, changed_names, is_initial = result
        self._user_dir_snapshot = dict(snapshot or {})
        names = {str(name) for name in (changed_names or []) if str(name)}
        if is_initial:
            # Первый diff после (пере)загрузки: базы для сравнения mtime нет,
            # но добавления/удаления восстанавливаются по кэшу метаданных.
            cached_user = {
                str(name)
                for name, meta in self._cached_presets_metadata.items()
                if isinstance(meta, dict) and not meta.get("is_builtin", False)
            }
            scan_by_key = {name.casefold(): name for name in (snapshot or {})}
            cached_by_key = {name.casefold(): name for name in cached_user}
            names |= {scan_by_key[key] for key in scan_by_key.keys() - cached_by_key.keys()}
            names |= {cached_by_key[key] for key in cached_by_key.keys() - scan_by_key.keys()}
        if not names:
            return
        self._apply_watch_event_names(names, overflow=False, page=page)

    def _on_user_dir_diff_failed(self, request_id: int, error: str, page=None) -> None:
        if request_id != self._dir_diff_request_id:
            return
        page = self._resolve_page(page)
        log(f"Ошибка diff каталога пресетов: {error}", "DEBUG")
        self._ui_dirty = True
        self.schedule_presets_reload(page)

    def _on_user_dir_diff_worker_finished(self, worker: UserPresetsDirDiffWorker) -> None:
        self._dir_diff_state_obj().schedule_pending_after_finish(
            worker,
            is_current_worker_finish=lambda _runtime, finished_worker: self._is_current_worker_finish(
                finished_worker,
                "_dir_diff_request_id",
            ),
            single_shot=self._single_shot_or_run,
            run_scheduled=self._run_scheduled_user_dir_diff,
        )

    def _run_scheduled_user_dir_diff(self) -> None:
        pending_page = self._dir_diff_state_obj().take_pending_for_scheduled_start()
        if pending_page is None:
            return
        self._request_user_dir_diff(pending_page)

    def _dir_diff_state_obj(self) -> LatestValueWorkerState:
        state = self.__dict__.get("_dir_diff_state")
        runtime = self.__dict__.get("_dir_diff_runtime")
        if state is None:
            if runtime is None:
                runtime = OneShotWorkerRuntime()
                self._dir_diff_runtime = runtime
            state = LatestValueWorkerState(runtime, empty_value=None, pending=None)
            self.__dict__["_dir_diff_state"] = state
        elif getattr(state, "runtime", None) is None and runtime is not None:
            state.runtime = runtime
        return state

    def _stop_metadata_workers(self) -> None:
        self._metadata_load_request_id += 1
        self._single_metadata_request_id += 1
        self._rows_plan_request_id += 1
        self._metadata_load_state_obj().reset()
        self._single_metadata_state_obj().reset()
        self._rows_plan_state_obj().reset()
        self._rows_plan_apply_scheduled = False
        self._pending_rows_plan_apply = None
        self._dir_diff_request_id += 1
        self._dir_diff_state_obj().reset()
        for attr, warning_prefix in (
            ("_metadata_load_runtime", "user presets metadata load worker"),
            ("_single_metadata_runtime", "user presets single metadata worker"),
            ("_rows_plan_runtime", "user presets rows plan worker"),
            ("_dir_diff_runtime", "user presets dir diff worker"),
        ):
            runtime = getattr(self, attr, None)
            if runtime is not None:
                runtime.stop(blocking=False, warning_prefix=warning_prefix)
                runtime.cancel()

    def on_presets_dir_changed(self, path: str, page=None) -> None:
        page = self._resolve_page(page)
        try:
            log(f"Обнаружены изменения в папке пресетов: {path}", "DEBUG")
            self._restart_watch_flush_timer(page)
        except Exception as e:
            log(f"Ошибка обработки изменений папки пресетов: {e}", "DEBUG")

    def schedule_presets_reload(self, page=None, delay_ms: int = 500) -> None:
        page = self._resolve_page(page)
        try:
            if self._watcher_reload_timer is None:
                self.attach_page(page)
            if self._watcher_reload_timer is None:
                raise RuntimeError("watcher reload timer not initialized")
            self._watcher_reload_timer.stop()
            self._watcher_reload_timer.start(delay_ms)
        except Exception as e:
            log(f"Ошибка планирования обновления пресетов: {e}", "DEBUG")

    def reload_presets_from_watcher(self, page=None) -> None:
        page = self._resolve_page(page)
        if not page.isVisible():
            self._ui_dirty = True
            return
        self.load_presets(page)

    def load_presets(self, page=None) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        metadata_load_state = self._metadata_load_state_obj()
        if metadata_load_state.is_busy():
            metadata_load_state.pending = page
            self._ui_dirty = True
            return

        self._ui_dirty = False

        def bind_worker(worker) -> None:
            worker.loaded.connect(
                lambda rid, all_presets, folder_state, started_at, p=page: self._on_metadata_loaded(
                    rid,
                    all_presets,
                    folder_state,
                    started_at,
                    p,
                )
            )
            worker.failed.connect(lambda rid, error, p=page: self._on_metadata_failed(rid, error, p))

        request_id, _worker = self._metadata_load_runtime.start_qthread_worker(
            worker_factory=lambda request_id: UserPresetsMetadataLoadWorker(
                request_id,
                adapter.load_all_metadata,
                adapter.load_folder_state,
                page,
            ),
            bind_worker=bind_worker,
            on_finished=self._on_metadata_worker_finished,
        )
        self._metadata_load_request_id = request_id

    def _on_metadata_loaded(
        self,
        request_id: int,
        all_presets: dict,
        folder_state: dict,
        started_at: float,
        page=None,
    ) -> None:
        if request_id != self._metadata_load_request_id:
            return
        if self._metadata_load_state_obj().has_pending():
            return
        page = self._resolve_page(page)
        self._cached_presets_metadata = dict(all_presets)
        self._cached_folder_state = dict(folder_state or {})
        if self.__dict__.pop("_watcher_directory_prepare_requested", False) and not self._watcher_active:
            self._watcher_directory_prepare_retry_from_metadata = True
            try:
                self.start_watching_presets(page)
            finally:
                self._watcher_directory_prepare_retry_from_metadata = False
        # После полной загрузки прежний scandir-снапшот устарел; следующий diff
        # (fallback-режим) построит новую базу сравнения.
        self._user_dir_snapshot = None
        if not page.isVisible():
            self._ui_dirty = True
            return
        self._ui_dirty = False
        self._request_rows_plan_refresh(all_presets, self._cached_folder_state, started_at, page)

    def _on_metadata_failed(self, request_id: int, error: str, page=None) -> None:
        if request_id != self._metadata_load_request_id:
            return
        if self._metadata_load_state_obj().has_pending():
            return
        _ = self._resolve_page(page)
        self._ui_dirty = True
        log(f"Ошибка загрузки пресетов: {error}", "ERROR")

    def _on_metadata_worker_finished(self, worker: UserPresetsMetadataLoadWorker) -> None:
        self._metadata_load_state_obj().schedule_pending_after_finish(
            worker,
            is_current_worker_finish=lambda _runtime, finished_worker: self._is_current_worker_finish(
                finished_worker,
                "_metadata_load_request_id",
            ),
            single_shot=self._single_shot_or_run,
            run_scheduled=self._run_scheduled_metadata_load,
        )

    def _schedule_metadata_load(self) -> None:
        self._metadata_load_state_obj().schedule_start(
            self._single_shot_or_run,
            self._run_scheduled_metadata_load,
        )

    def _run_scheduled_metadata_load(self) -> None:
        pending_page = self._metadata_load_state_obj().take_pending_for_scheduled_start()
        if pending_page is None:
            return
        self.load_presets(pending_page)

    def _metadata_load_state_obj(self) -> LatestValueWorkerState:
        state = self.__dict__.get("_metadata_load_state")
        if state is None:
            runtime = self.__dict__.get("_metadata_load_runtime")
            if runtime is None:
                runtime = OneShotWorkerRuntime()
                self._metadata_load_runtime = runtime
            state = LatestValueWorkerState(runtime, empty_value=None)
            self._metadata_load_state = state
        return state

    @property
    def _metadata_load_pending_page(self):
        return self._metadata_load_state_obj().pending

    @_metadata_load_pending_page.setter
    def _metadata_load_pending_page(self, value) -> None:
        self._metadata_load_state_obj().pending = value

    @property
    def _metadata_load_start_scheduled(self) -> bool:
        return bool(self._metadata_load_state_obj().start_scheduled)

    @_metadata_load_start_scheduled.setter
    def _metadata_load_start_scheduled(self, value: bool) -> None:
        self._metadata_load_state_obj().start_scheduled = bool(value)

    def refresh_presets_view_if_possible(self, page=None) -> None:
        page = self._resolve_page(page)
        if self._cached_presets_metadata:
            self._ui_dirty = False
            self.refresh_presets_view_from_cache(page)
            return
        adapter = self._resolve_adapter()
        try:
            cached = adapter.cached_metadata()
        except Exception:
            hidden_error()
            cached = None
        if cached:
            self._cached_presets_metadata = dict(cached)
            self._ui_dirty = False
            self.refresh_presets_view_from_cache(page)
            return
        self.load_presets(page)

    def refresh_presets_view_from_cache(self, page=None) -> None:
        _ = self._resolve_page(page)
        if not self._cached_presets_metadata:
            self.load_presets(page)
            return
        if self._cached_folder_state is None:
            self.load_presets(page)
            return
        self._request_rows_plan_refresh(self._cached_presets_metadata, self._cached_folder_state, None, page)

    def _request_rows_plan_refresh(
        self,
        all_presets: dict[str, dict[str, object]],
        folder_state: dict[str, Any] | None,
        started_at: float | None,
        page=None,
    ) -> None:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        build_rows_plan = adapter.build_rows_plan
        pending_request = (dict(all_presets or {}), dict(folder_state or {}), started_at, page)
        rows_plan_state = self._rows_plan_state_obj()

        if rows_plan_state.is_busy():
            rows_plan_state.pending = pending_request
            return

        def bind_worker(worker) -> None:
            worker.loaded.connect(lambda rid, plan, started, p=page: self._on_rows_plan_loaded(rid, plan, started, p))
            worker.failed.connect(lambda rid, error, p=page: self._on_rows_plan_failed(rid, error, p))

        request_id, _worker = self._rows_plan_runtime.start_qthread_worker(
            worker_factory=lambda request_id: UserPresetsRowsPlanWorker(
                request_id,
                build_rows_plan,
                all_presets=all_presets,
                query=self.current_search_query(page),
                selected_source_file_name=adapter.selected_source_file_name,
                language=str(getattr(page, "_ui_language", "") or ""),
                folder_state=folder_state,
                started_at=started_at,
                parent=page,
            ),
            bind_worker=bind_worker,
            on_finished=self._on_rows_plan_worker_finished,
        )
        self._rows_plan_request_id = request_id

    def _on_rows_plan_loaded(self, request_id: int, plan, started_at: float | None, page=None) -> None:
        if request_id != self._rows_plan_request_id:
            return
        if self._rows_plan_state_obj().has_pending():
            return
        page = self._resolve_page(page)
        self._schedule_rows_plan_apply(plan, started_at, page)

    def _schedule_rows_plan_apply(self, plan, started_at: float | None, page=None) -> None:
        self._pending_rows_plan_apply = (plan, started_at, page)
        if self.__dict__.get("_rows_plan_apply_scheduled", False):
            return
        self._rows_plan_apply_scheduled = True
        try:
            QTimer.singleShot(0, self._run_scheduled_rows_plan_apply)
        except Exception:
            hidden_error()
            self._run_scheduled_rows_plan_apply()

    def _run_scheduled_rows_plan_apply(self) -> None:
        pending = self.__dict__.get("_pending_rows_plan_apply")
        self._pending_rows_plan_apply = None
        self._rows_plan_apply_scheduled = False
        if pending is None:
            return
        if (
            self._rows_plan_state_obj().has_pending()
            or self._rows_plan_state_obj().start_scheduled
        ):
            return
        plan, started_at, page = pending
        _ = self._resolve_page(page)
        adapter = self._resolve_adapter()
        if callable(adapter.apply_rows_plan):
            apply_started_at = time.perf_counter()
            try:
                adapter.apply_rows_plan(plan, started_at)
            finally:
                _log_user_presets_timing("user_presets.rows_plan.apply", apply_started_at)

    def _on_rows_plan_failed(self, request_id: int, error: str, page=None) -> None:
        if request_id != self._rows_plan_request_id:
            return
        if self._rows_plan_state_obj().has_pending():
            return
        self._ui_dirty = True
        log(f"Ошибка подготовки списка пресетов: {error}", "ERROR")

    def _on_rows_plan_worker_finished(self, worker: UserPresetsRowsPlanWorker) -> None:
        self._rows_plan_state_obj().schedule_pending_after_finish(
            worker,
            is_current_worker_finish=lambda _runtime, finished_worker: self._is_current_worker_finish(
                finished_worker,
                "_rows_plan_request_id",
            ),
            single_shot=self._single_shot_or_run,
            run_scheduled=self._run_scheduled_rows_plan_refresh,
        )

    def _schedule_rows_plan_refresh(self) -> None:
        self._rows_plan_state_obj().schedule_start(
            self._single_shot_or_run,
            self._run_scheduled_rows_plan_refresh,
        )

    def _run_scheduled_rows_plan_refresh(self) -> None:
        pending = self._rows_plan_state_obj().take_pending_for_scheduled_start()
        if pending is None:
            return
        all_presets, folder_state, started_at, page = pending
        self._request_rows_plan_refresh(all_presets, folder_state, started_at, page)

    def _rows_plan_state_obj(self) -> LatestValueWorkerState:
        state = self.__dict__.get("_rows_plan_state")
        if state is None:
            runtime = self.__dict__.get("_rows_plan_runtime")
            if runtime is None:
                runtime = OneShotWorkerRuntime()
                self._rows_plan_runtime = runtime
            state = LatestValueWorkerState(runtime, empty_value=None, pending=None)
            self._rows_plan_state = state
        return state

    @property
    def _rows_plan_pending(self):
        return self._rows_plan_state_obj().pending

    @_rows_plan_pending.setter
    def _rows_plan_pending(self, value) -> None:
        self._rows_plan_state_obj().pending = value

    def _single_shot_or_run(self, _delay: int, callback) -> None:
        try:
            QTimer.singleShot(0, callback)
        except Exception:
            hidden_error()
            callback()

    def remove_deleted_preset_locally(self, name: str, page=None) -> bool:
        page = self._resolve_page(page)
        adapter = self._resolve_adapter()
        normalized_name = str(name or "").strip()
        if not normalized_name:
            return False

        removed_metadata = False
        for key in _preset_metadata_keys(normalized_name):
            if key in self._cached_presets_metadata:
                self._cached_presets_metadata.pop(key, None)
                removed_metadata = True

        model = getattr(page, "_presets_model", None)
        if model is None:
            return False
        if model.find_preset_row(normalized_name) < 0:
            # Строки нет в модели (например, отфильтрована поиском) —
            # обновления кэша достаточно.
            self._ui_dirty = not removed_metadata
            return removed_metadata
        if not model.remove_preset(normalized_name):
            return False

        self._ui_dirty = not removed_metadata
        return True

    def add_created_preset_locally(self, file_name: str, display_name: str, page=None) -> bool:
        page = self._resolve_page(page)
        normalized_file_name = str(file_name or "").strip()
        normalized_display_name = str(display_name or normalized_file_name).strip() or normalized_file_name
        if not normalized_file_name:
            return False

        query = self.current_search_query(page)
        metadata = {
            "file_name": normalized_file_name,
            "display_name": normalized_display_name,
            "description": "",
            "modified_display": "",
            "is_builtin": False,
            "icon_color": "",
        }
        self._cached_presets_metadata[normalized_file_name] = metadata

        folder_key = "common"
        try:
            from presets.folders import classify_preset_folder

            folder_key = classify_preset_folder(normalized_display_name or normalized_file_name, self._scope_key)
        except Exception:
            hidden_error()
            folder_key = "common"

        if self._cached_folder_state is not None:
            self._cached_folder_state.setdefault("items", {}).setdefault(
                normalized_file_name,
                {"folder_key": folder_key, "order": None, "rating": 0},
            )

        self._request_single_metadata_refresh(normalized_file_name, page)

        if query and query not in normalized_display_name.lower():
            self._ui_dirty = False
            return True

        model = getattr(page, "_presets_model", None)
        if model is None:
            return False
        if not model.insert_preset(
            {
                "kind": "preset",
                "name": normalized_display_name,
                "file_name": normalized_file_name,
                "description": "",
                "date": "",
                "is_active": False,
                "is_builtin": False,
                "icon_color": "",
                "depth": 1,
                "folder_key": folder_key,
                "is_pinned": False,
                "rating": 0,
            }
        ):
            return False

        self._ui_dirty = False
        return True

    def _is_current_worker_finish(self, worker, request_attr: str) -> bool:
        request_id = getattr(worker, "_request_id", getattr(worker, "request_id", None))
        if request_id is None:
            runtime_attr = {
                "_metadata_load_request_id": "_metadata_load_runtime",
                "_single_metadata_request_id": "_single_metadata_runtime",
                "_rows_plan_request_id": "_rows_plan_runtime",
                "_dir_diff_request_id": "_dir_diff_runtime",
            }.get(str(request_attr or ""))
            current_runtime = getattr(self, str(runtime_attr or ""), None)
            current_worker = getattr(current_runtime, "worker", None)
            if current_worker is not None:
                return worker is current_worker
            return True
        try:
            return int(request_id) == int(getattr(self, request_attr, -1))
        except (TypeError, ValueError):
            return False

    def rename_preset_locally(self, current_name: str, next_file_name: str, display_name: str, page=None) -> bool:
        page = self._resolve_page(page)
        current_file_name = str(current_name or "").strip()
        new_file_name = str(next_file_name or "").strip()
        new_display_name = str(display_name or "").strip()
        if not current_file_name or not new_file_name:
            return False

        query = self.current_search_query(page)
        if query and query not in new_display_name.lower():
            return False

        model = getattr(page, "_presets_model", None)
        if model is None or not model.rename_preset(current_file_name, new_file_name, name=new_display_name):
            return False

        metadata = None
        for key in _preset_metadata_keys(current_file_name):
            candidate = self._cached_presets_metadata.pop(key, None)
            if isinstance(candidate, dict):
                metadata = dict(candidate)
                break
        if metadata is None:
            metadata = {}
        metadata["file_name"] = new_file_name
        metadata["display_name"] = new_display_name or new_file_name
        # Встроенный пресет ищется по имени файла, поэтому флаг прежнего имени
        # к новому не относится; точное значение принесёт фоновое обновление.
        metadata["can_reset_to_builtin"] = False
        self._cached_presets_metadata[new_file_name] = metadata
        self._ui_dirty = False
        return True

    def recover_missing_deleted_preset(self, name: str, page=None) -> None:
        page = self._resolve_page(page)

        normalized_name = str(name or "").strip()
        if normalized_name:
            self._cached_presets_metadata.pop(normalized_name, None)
            if not normalized_name.lower().endswith(".txt"):
                self._cached_presets_metadata.pop(f"{normalized_name}.txt", None)

        if page.isVisible() and self._cached_presets_metadata:
            self._ui_dirty = False
            self.refresh_presets_view_from_cache(page)
            return

        self._ui_dirty = True
        if page.isVisible():
            self.load_presets(page)


def _preset_metadata_keys(name: str) -> tuple[str, ...]:
    normalized_name = str(name or "").strip()
    if not normalized_name:
        return ()
    if normalized_name.lower().endswith(".txt"):
        return (normalized_name,)
    return (normalized_name, f"{normalized_name}.txt")
