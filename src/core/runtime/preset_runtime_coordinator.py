from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable, Optional

from PyQt6.QtCore import QFileSystemWatcher, QTimer, QObject, QThread, pyqtSignal

from settings.mode import is_preset_launch_method, normalize_launch_method
from log.log import log
from core.background.one_shot_worker_runtime import OneShotWorkerRuntime
from utils.hidden_errors import hidden_error


PRESET_SWITCH_REFRESH_DEBOUNCE_MS = 180
# Собственное сохранение может породить несколько fs-событий (atomic save —
# temp+rename); подавляем их окном по времени, а не «одним событием».
PRESET_OWN_SAVE_SUPPRESS_WINDOW_SEC = 1.5
PRESET_WATCH_REARM_RETRY_MS = 150
PRESET_WATCH_REARM_MAX_ATTEMPTS = 20


@dataclass(frozen=True)
class PendingPresetApply:
    launch_method: str
    reason: str
    preset_file_name: str


@dataclass(frozen=True)
class PendingPresetWatch:
    launch_method: str
    preset_file_name: str


class PresetWatchPathResolveWorker(QThread):
    loaded = pyqtSignal(int, str)
    failed = pyqtSignal(int, str)

    def __init__(
        self,
        request_id: int,
        *,
        pending: PendingPresetWatch | None,
        get_preset_source_path_by_file_name,
        get_active_preset_path,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._request_id = int(request_id)
        self._pending = pending
        self._get_preset_source_path_by_file_name = get_preset_source_path_by_file_name
        self._get_active_preset_path = get_active_preset_path

    def run(self) -> None:
        try:
            path = self._resolve_path()
        except Exception as exc:
            self.failed.emit(self._request_id, str(exc))
            return
        self.loaded.emit(self._request_id, str(path or ""))

    def _resolve_path(self) -> str:
        pending = self._pending
        if pending is not None:
            method = normalize_launch_method(pending.launch_method, default="")
            file_name = str(pending.preset_file_name or "").strip()
            resolver = self._get_preset_source_path_by_file_name
            if method and file_name and callable(resolver):
                return str(resolver(method, file_name) or "")
        get_active_path = self._get_active_preset_path
        if callable(get_active_path):
            return str(get_active_path() or "")
        return ""



def _preset_display_stem(file_name: str) -> str:
    text = str(file_name or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    return text[:-4] if text.lower().endswith(".txt") else text

class PresetRuntimeCoordinator(QObject):
    """Координирует применение выбранного source preset вне UI-страниц.

    UI передаёт callback-и, а правило применения source preset живёт здесь.
    """

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        presets_feature,
        ui_state_store,
        get_launch_method: Callable[[], str],
        get_active_preset_path: Callable[[], str],
        get_preset_source_path_by_file_name: Callable[[str, str], str] | None = None,
        refresh_after_switch: Callable[[], None],
        request_selected_source_preset_apply: Callable[[str, str, str], bool],
        request_preset_content_apply: Callable[[str, str, str], bool],
    ) -> None:
        super().__init__(parent)
        self._presets_feature = presets_feature
        self._ui_state_store = ui_state_store
        self._get_launch_method = get_launch_method
        self._get_active_preset_path = get_active_preset_path
        self._get_preset_source_path_by_file_name = get_preset_source_path_by_file_name
        self._refresh_after_switch = refresh_after_switch
        self._request_selected_source_preset_apply_callback = request_selected_source_preset_apply
        self._request_preset_content_apply = request_preset_content_apply

        self._active_preset_file_watcher: QFileSystemWatcher | None = None
        self._active_preset_file_refresh_timer: QTimer | None = None
        self._preset_switch_refresh_timer: QTimer | None = None
        self._active_preset_file_path: str = ""
        self._pending_preset_content_apply: PendingPresetApply | None = None
        self._last_active_preset_key: tuple[str, str] | None = None
        # (режим, имя файла в исходном регистре) — то, что публикуется в store.
        self._active_preset_projection: tuple[str, str] | None = None
        self._active_preset_revision_publish_pending = False
        self._active_preset_file_watcher_setup_pending = False
        self._pending_active_preset_watch: PendingPresetWatch | None = None
        self._pending_refresh_after_switch_reason = ""
        self._pending_own_preset_content_file_name = ""
        self._own_preset_content_suppress_deadline = 0.0
        self._active_preset_watch_rearm_timer: QTimer | None = None
        self._active_preset_watch_rearm_attempts = 0
        self._preset_content_apply_timer: QTimer | None = None
        self._active_preset_watch_runtime = OneShotWorkerRuntime()
        self._active_preset_watch_runtime_request_id = 0

    def setup_active_preset_file_watcher(self) -> None:
        """Вешает watcher на файл выбранного пресета.

        Путь к файлу ищет фоновый поток: первый поиск читает заголовки всех
        пресетов в папке, и в GUI-потоке это задерживало кадр на ~240 мс
        сразу после появления окна.
        """
        self._schedule_active_preset_file_watcher_setup()

    def _apply_active_preset_watch_path(self, watched_path: str) -> None:
        if not watched_path:
            return

        watcher = self._active_preset_file_watcher
        if watcher is None:
            watcher = QFileSystemWatcher(self)
            watcher.fileChanged.connect(self._on_active_preset_file_changed)
            self._active_preset_file_watcher = watcher

        timer = self._active_preset_file_refresh_timer
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._run_refresh_after_switch)
            self._active_preset_file_refresh_timer = timer

        if watched_path != str(self.__dict__.get("_active_preset_file_path", "") or ""):
            # Ожидание «файл вернётся» относилось к прежнему пресету.
            self._active_preset_change_waits_for_file = False
        self._active_preset_file_path = watched_path
        self._active_preset_watch_rearm_attempts = 0

        try:
            current = set(watcher.files() or [])
            desired = {watched_path}
            for path in (current - desired):
                watcher.removePath(path)
            for path in (desired - current):
                watcher.addPath(path)
        except Exception:
            hidden_error()
            try:
                if watched_path not in (watcher.files() or []):
                    watcher.addPath(watched_path)
            except Exception:
                hidden_error()

    def handle_preset_switched(self, launch_method: str, preset_file_name: str) -> None:
        method = normalize_launch_method(launch_method, default="")
        if not self._is_current_preset_method(method):
            return

        selected_file_name = str(preset_file_name or "").strip()
        active_key = (method, selected_file_name.lower())
        active_changed = self._last_active_preset_key != active_key
        self._last_active_preset_key = active_key
        previous_projection = self.__dict__.get("_active_preset_projection")
        self._active_preset_projection = (method, selected_file_name)
        if not active_changed:
            log(
                f"Повторное переключение на тот же preset пропущено: {selected_file_name}",
                "DEBUG",
            )
            if previous_projection != self._active_preset_projection:
                # Runtime уже на этом пресете, а страницам показывали запасной
                # (вернулся пропавший файл): обновляем только показ.
                self._publish_active_preset_revision_deferred()
                self.schedule_refresh_after_preset_switch()
            return
        log(f"Пресет переключен: {selected_file_name}", "INFO")
        self._schedule_active_preset_file_watcher_setup(
            launch_method=method,
            preset_file_name=selected_file_name,
        )
        # Быстрые щелчки склеивает switch pipeline (restart_flow, debounce
        # SELECTED_SOURCE_PRESET_APPLY_DEBOUNCE_MS): второй таймер здесь лишь
        # добавлял полсекунды к каждому переключению.
        self._request_selected_source_preset_apply(
            launch_method=method,
            reason="preset_switched",
            preset_file_name=selected_file_name,
        )
        try:
            store = self._ui_state_store
            if store is not None:
                self._publish_active_preset_revision_deferred()
        except Exception:
            hidden_error()
        self.schedule_refresh_after_preset_switch()

    def handle_selection_fallback(self, launch_method: str, missing_file_name: str, used_file_name: str) -> None:
        """Выбранный пресет не найден, для запуска взят запасной.

        Пользователю — сообщение; страницам — запасной как активный. Работающий
        DPI сам по себе не переключаем: он продолжает на прежних настройках,
        а следующий запуск возьмёт запасной (или вернувшийся выбранный)."""
        method = normalize_launch_method(launch_method, default="")
        if not self._is_current_preset_method(method):
            return
        used = str(used_file_name or "").strip()
        if not used:
            return
        missing_name = _preset_display_stem(missing_file_name)
        used_name = _preset_display_stem(used)
        try:
            store = self._ui_state_store
            if store is not None:
                store.set_last_status_message(
                    f"Пресет «{missing_name}» не найден — используется «{used_name}». "
                    "Вернётся файл — вернётся и выбор."
                )
        except Exception:
            hidden_error()
        # _last_active_preset_key не трогаем: это пресет, на котором реально
        # работает runtime. Запасной — только показ; иначе щелчок по нему
        # считался бы «уже выбран», и DPI нельзя было бы на него перевести.
        self._active_preset_projection = (method, used)
        self._publish_active_preset_revision_deferred()
        self.schedule_refresh_after_preset_switch()

    def handle_selection_restored(self, launch_method: str, preset_file_name: str) -> None:
        """Вернулся выбранный файл. На чём сейчас работает runtime — неизвестно
        (мог перезапуститься на запасном), поэтому применяем без сравнения с
        последним переключением. Одинаковый конфиг runner распознаёт сам."""
        method = normalize_launch_method(launch_method, default="")
        if not self._is_current_preset_method(method):
            return
        self._last_active_preset_key = None
        self.handle_preset_switched(method, preset_file_name)

    def handle_preset_identity_changed(self, launch_method: str, preset_file_name: str) -> None:
        method = normalize_launch_method(launch_method, default="")
        if not self._is_current_preset_method(method):
            return

        log(f"Идентичность активного пресета обновлена: {preset_file_name}", "INFO")
        selected_file_name = str(preset_file_name or "").strip()
        if selected_file_name:
            self._last_active_preset_key = (method, selected_file_name.lower())
            self._active_preset_projection = (method, selected_file_name)
        self._schedule_active_preset_file_watcher_setup(
            launch_method=method,
            preset_file_name=selected_file_name,
        )
        try:
            store = self._ui_state_store
            if store is not None:
                self._publish_active_preset_revision_deferred()
        except Exception:
            hidden_error()
        self.schedule_refresh_after_preset_switch()

    def handle_preset_content_changed(
        self,
        launch_method: str,
        preset_file_name: str,
        *,
        reason: str = "preset_content_changed",
    ) -> None:
        """Обновляет watcher после сохранения активного source preset-а."""
        method = normalize_launch_method(launch_method, default="")
        current_method = normalize_launch_method(self._get_launch_method(), default="")
        if not method or method != current_method or not is_preset_launch_method(method):
            return

        updated_file_name = str(preset_file_name or "").strip()
        if not updated_file_name or not self._is_selected_source_preset(method, updated_file_name):
            return

        self._schedule_preset_content_apply(
            launch_method=method,
            preset_file_name=updated_file_name,
            reason=reason,
        )

    def _request_selected_source_preset_apply(
        self,
        *,
        launch_method: str,
        reason: str = "preset_switched",
        preset_file_name: str = "",
    ) -> None:
        try:
            method = normalize_launch_method(launch_method, default="")
            if not self._is_current_preset_method(method):
                return
            self._request_selected_source_preset_apply_callback(
                method,
                reason,
                str(preset_file_name or "").strip(),
            )
        except Exception:
            hidden_error()
            return

    def _schedule_preset_content_apply(
        self,
        *,
        launch_method: str,
        preset_file_name: str,
        reason: str = "preset_content_changed",
        delay_ms: int = 0,
    ) -> None:
        method = normalize_launch_method(launch_method, default="")
        selected_file_name = str(preset_file_name or "").strip()
        apply_reason = str(reason or "preset_content_changed").strip() or "preset_content_changed"
        # Окно ставится до fs-события: watcher может доставить fileChanged от
        # собственного сохранения раньше, чем отработает отложенный apply.
        self._pending_own_preset_content_file_name = self._normalize_preset_file_name(selected_file_name)
        self._own_preset_content_suppress_deadline = time.monotonic() + PRESET_OWN_SAVE_SUPPRESS_WINDOW_SEC
        self._pending_preset_content_apply = PendingPresetApply(
            launch_method=method,
            reason=apply_reason,
            preset_file_name=selected_file_name,
        )
        try:
            timer = self._preset_content_apply_timer
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(self._apply_pending_preset_content_change)
                self._preset_content_apply_timer = timer
            timer.start(max(0, int(delay_ms)))
        except Exception:
            hidden_error()
            self._apply_pending_preset_content_change()

    def _apply_pending_preset_content_change(self) -> None:
        pending = self._pending_preset_content_apply
        self._pending_preset_content_apply = None
        if pending is None:
            return

        self._schedule_active_preset_file_watcher_setup(
            launch_method=pending.launch_method,
            preset_file_name=pending.preset_file_name,
        )
        self._pending_own_preset_content_file_name = self._normalize_preset_file_name(pending.preset_file_name)
        self._own_preset_content_suppress_deadline = time.monotonic() + PRESET_OWN_SAVE_SUPPRESS_WINDOW_SEC
        self._publish_active_preset_content_changed(pending.preset_file_name, reason=pending.reason)
        self._request_refresh_after_switch(reason=pending.reason)
        self._request_preset_content_apply(
            pending.launch_method,
            pending.reason,
            pending.preset_file_name,
        )

    def _publish_active_preset_content_changed(self, path: str, *, reason: str = "preset_content_changed") -> None:
        if not str(path or "").strip():
            return
        try:
            store = self._ui_state_store
            if store is not None:
                try:
                    store.bump_preset_content_revision(
                        content_change_kind=str(reason or "preset_content_changed").strip()
                    )
                except TypeError as exc:
                    if "content_change_kind" not in str(exc):
                        raise
                    store.bump_preset_content_revision()
        except Exception:
            hidden_error()

    def _publish_active_preset_revision_deferred(self) -> None:
        """Будит UI-подписчиков после завершения текущего клика."""
        if self._active_preset_revision_publish_pending:
            return
        self._active_preset_revision_publish_pending = True
        try:
            QTimer.singleShot(0, self._publish_pending_active_preset_revision)
        except Exception:
            hidden_error()
            self._active_preset_revision_publish_pending = False
            self._publish_active_preset_revision_now()

    def _publish_pending_active_preset_revision(self) -> None:
        self._active_preset_revision_publish_pending = False
        self._publish_active_preset_revision_now()

    def _publish_active_preset_revision_now(self) -> None:
        try:
            store = self._ui_state_store
            if store is not None:
                projection = self.__dict__.get("_active_preset_projection")
                if not isinstance(projection, tuple) or len(projection) < 2:
                    last_key = self._last_active_preset_key
                    projection = last_key if isinstance(last_key, tuple) and len(last_key) > 1 else ("", "")
                method, file_name = str(projection[0] or ""), str(projection[1] or "")
                try:
                    store.bump_active_preset_revision(file_name=file_name, launch_method=method)
                except TypeError as exc:
                    if "launch_method" in str(exc):
                        store.bump_active_preset_revision(file_name=file_name)
                    elif "file_name" in str(exc):
                        store.bump_active_preset_revision()
                    else:
                        raise
        except Exception:
            hidden_error()

    def _schedule_active_preset_file_watcher_setup(
        self,
        *,
        launch_method: str = "",
        preset_file_name: str = "",
    ) -> None:
        """Перевешивает watcher после текущего GUI-события, не внутри клика."""
        method = normalize_launch_method(launch_method, default="")
        file_name = str(preset_file_name or "").strip()
        if method and file_name:
            self._pending_active_preset_watch = PendingPresetWatch(
                launch_method=method,
                preset_file_name=file_name,
            )
        runtime = self.__dict__.get("_active_preset_watch_runtime")
        if runtime is None:
            runtime = OneShotWorkerRuntime()
            self._active_preset_watch_runtime = runtime
        if runtime.is_running():
            self._active_preset_file_watcher_setup_pending = True
            return
        # Свежий прямой старт делает возможный старый "нужен перезапуск" флаг
        # неактуальным: без сброса результат нового worker-а был бы отброшен
        # в _on_active_preset_watch_path_loaded, а перезапуск ушёл бы уже без
        # pending и повесил watcher на устаревший путь.
        self._active_preset_file_watcher_setup_pending = False
        self._start_active_preset_watch_worker()

    def _start_active_preset_watch_worker(self) -> None:
        runtime = self.__dict__.get("_active_preset_watch_runtime")
        if runtime is None:
            runtime = OneShotWorkerRuntime()
            self._active_preset_watch_runtime = runtime
        if runtime.is_running():
            # Уже работающий worker запущен более поздним прямым стартом и
            # несёт самый свежий pending — отложенный перезапуск не нужен.
            return
        pending = self._pending_active_preset_watch
        self._pending_active_preset_watch = None
        try:
            request_id, _worker = runtime.start_qthread_worker(
                worker_factory=lambda request_id: PresetWatchPathResolveWorker(
                    request_id,
                    pending=pending,
                    get_preset_source_path_by_file_name=self._get_preset_source_path_by_file_name,
                    get_active_preset_path=self._get_active_preset_path,
                    parent=self,
                ),
                on_loaded=self._on_active_preset_watch_path_loaded,
                on_failed=self._on_active_preset_watch_path_failed,
                on_finished=self._on_active_preset_watch_worker_finished,
            )
            self._active_preset_watch_runtime_request_id = request_id
        except Exception:
            self._pending_active_preset_watch = pending
            log("PresetRuntimeCoordinator: не удалось запустить Worker watcher активного preset", "DEBUG")

    def _on_active_preset_watch_path_loaded(self, request_id: int, watched_path: str) -> None:
        runtime = self.__dict__.get("_active_preset_watch_runtime")
        if runtime is None or not runtime.is_current(request_id):
            return
        if self.__dict__.get("_active_preset_file_watcher_setup_pending", False):
            return
        self._apply_active_preset_watch_path(str(watched_path or ""))

    def _on_active_preset_watch_path_failed(self, request_id: int, error: str) -> None:
        runtime = self.__dict__.get("_active_preset_watch_runtime")
        if runtime is None or not runtime.is_current(request_id):
            return
        log(f"PresetRuntimeCoordinator: не удалось подготовить watcher активного preset: {error}", "DEBUG")

    def _on_active_preset_watch_worker_finished(self, worker) -> None:
        if not self._accept_current_active_preset_watch_worker_finished(worker):
            return
        if not self.__dict__.get("_active_preset_file_watcher_setup_pending", False):
            return
        self._active_preset_file_watcher_setup_pending = False
        try:
            QTimer.singleShot(0, self._start_active_preset_watch_worker)
        except Exception:
            hidden_error()
            self._start_active_preset_watch_worker()

    def _accept_current_active_preset_watch_worker_finished(self, worker) -> bool:
        request_id = getattr(worker, "_request_id", None)
        if request_id is None:
            return False
        try:
            current_request_id = int(self.__dict__.get("_active_preset_watch_runtime_request_id", 0) or 0)
            if int(request_id) != current_request_id:
                return False
        except (TypeError, ValueError):
            return False
        self._active_preset_watch_runtime_request_id = 0
        return True

    def _is_selected_source_preset(self, launch_method: str, preset_file_name: str) -> bool:
        try:
            return bool(
                self._presets_feature.is_selected_source_preset_file(
                    launch_method,
                    preset_file_name,
                )
            )
        except Exception:
            hidden_error()
            return False

    def _is_current_preset_method(self, launch_method: str) -> bool:
        method = normalize_launch_method(launch_method, default="")
        if not method or not is_preset_launch_method(method):
            return False
        current_method = normalize_launch_method(self._get_launch_method(), default="")
        return bool(current_method and method == current_method)

    def schedule_refresh_after_preset_switch(
        self,
        delay_ms: int = PRESET_SWITCH_REFRESH_DEBOUNCE_MS,
        *,
        reason: str = "",
    ) -> None:
        self._pending_refresh_after_switch_reason = str(reason or "").strip()
        try:
            timer = self._preset_switch_refresh_timer
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(self._run_refresh_after_switch)
                self._preset_switch_refresh_timer = timer
            timer.start(max(0, int(delay_ms)))
        except Exception:
            hidden_error()
            try:
                self._run_refresh_after_switch()
            except Exception:
                hidden_error()

    def _run_refresh_after_switch(self) -> None:
        reason = str(self.__dict__.get("_pending_refresh_after_switch_reason", "") or "").strip()
        self._pending_refresh_after_switch_reason = ""
        self._request_refresh_after_switch(reason=reason)

    def _request_refresh_after_switch(self, *, reason: str = "") -> None:
        refresh = self._refresh_after_switch
        clean_reason = str(reason or "").strip()
        try:
            refresh(reason=clean_reason)
        except TypeError:
            refresh()

    def _on_active_preset_file_changed(self, path: str) -> None:
        desired = str(self.__dict__.get("_active_preset_file_path", "") or "")
        self._active_preset_watch_rearm_attempts = 0
        self._ensure_active_preset_watch_armed()

        if self._consume_own_preset_file_change(path):
            return

        if desired and not os.path.exists(desired):
            # Файл удалён или переименован вне программы (или редактор
            # сохраняет через «удалить и создать заново»). Применять нечего:
            # пустой/чужой пресет не должен подменять работающий. Если файл
            # вернётся, _ensure_active_preset_watch_armed доведёт правку.
            self._active_preset_change_waits_for_file = True
            log(
                f"Активный пресет пропал с диска: {desired}. "
                "DPI продолжает работать на прежних настройках",
                # не беда: через миг его возвращает редактор или замена встроенной копией; не вернулся — скажет
                # _ensure_active_preset_watch_armed
                "INFO",
            )
            return

        self._apply_external_active_preset_change(desired or path)

    def _apply_external_active_preset_change(self, path: str) -> None:
        try:
            self._publish_active_preset_content_changed(path)
        except Exception:
            hidden_error()

        try:
            timer = self._active_preset_file_refresh_timer
            if timer is not None:
                self._pending_refresh_after_switch_reason = "preset_content_changed"
                timer.start(200)
            else:
                self.schedule_refresh_after_preset_switch(reason="preset_content_changed")
        except Exception:
            hidden_error()
            try:
                self.schedule_refresh_after_preset_switch(reason="preset_content_changed")
            except Exception:
                hidden_error()

        self._request_external_preset_content_apply(path)

    def _request_external_preset_content_apply(self, path: str) -> None:
        """Внешняя правка выбранного пресета обязана дойти до runtime,
        а не только до UI: watcher видит лишь активный source preset."""
        try:
            method = normalize_launch_method(self._get_launch_method(), default="")
            if not is_preset_launch_method(method):
                return
            self._request_preset_content_apply(
                method,
                "preset_file_external_change",
                self._normalize_preset_file_name(path),
            )
        except Exception:
            log("PresetRuntimeCoordinator: не удалось применить внешнее изменение пресета", "DEBUG")

    def _ensure_active_preset_watch_armed(self) -> None:
        """Возвращает слежение после atomic save (temp+rename): файл может
        на мгновение отсутствовать, и одиночный addPath молча проваливается."""
        watcher = self._active_preset_file_watcher
        desired = str(self.__dict__.get("_active_preset_file_path", "") or "")
        if watcher is None or not desired:
            return
        try:
            if desired in (watcher.files() or []) or watcher.addPath(desired):
                self._active_preset_watch_rearm_attempts = 0
                if self.__dict__.pop("_active_preset_change_waits_for_file", False):
                    self._apply_external_active_preset_change(desired)
                return
        except Exception:
            hidden_error()

        attempts = int(self.__dict__.get("_active_preset_watch_rearm_attempts", 0) or 0)
        if attempts >= PRESET_WATCH_REARM_MAX_ATTEMPTS:
            if self.__dict__.get("_active_preset_change_waits_for_file", False):
                log(f"Активный пресет так и не вернулся на диск: {desired}. DPI работает на прежних настройках", "WARNING")
            return
        self._active_preset_watch_rearm_attempts = attempts + 1
        timer = self._active_preset_watch_rearm_timer
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._ensure_active_preset_watch_armed)
            self._active_preset_watch_rearm_timer = timer
        timer.start(PRESET_WATCH_REARM_RETRY_MS)

    def _consume_own_preset_file_change(self, path: str) -> bool:
        changed_file_name = self._normalize_preset_file_name(path)
        if self._was_recent_own_preset_write(changed_file_name):
            # Запись сделало само приложение (в т.ч. автосохранение редактора
            # без publish): это не внешняя правка, apply решает publish-путь.
            return True

        pending_file_name = str(self.__dict__.get("_pending_own_preset_content_file_name", "") or "").strip()
        if not pending_file_name:
            return False
        deadline = float(self.__dict__.get("_own_preset_content_suppress_deadline", 0.0) or 0.0)
        if deadline and time.monotonic() > deadline:
            self._pending_own_preset_content_file_name = ""
            self._own_preset_content_suppress_deadline = 0.0
            return False
        active_file_name = self._normalize_preset_file_name(self.__dict__.get("_active_preset_file_path", ""))
        return changed_file_name in {pending_file_name, active_file_name}

    @staticmethod
    def _was_recent_own_preset_write(file_name: str) -> bool:
        try:
            from presets.own_write_registry import was_recent_own_preset_write

            return was_recent_own_preset_write(file_name)
        except Exception:
            hidden_error()
            return False

    @staticmethod
    def _normalize_preset_file_name(path_or_file_name: str) -> str:
        text = str(path_or_file_name or "").strip().replace("\\", "/")
        if "/" in text:
            text = text.rsplit("/", 1)[-1]
        return text.lower()
