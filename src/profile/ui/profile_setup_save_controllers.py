"""Контроллеры записи страницы profile: write-очередь и save-подсистемы.

Вынесено из profile_setup_page.py (этап 4, фаза B, чанк M3) одним модулем:
write-serialization очередь (C1) и все её клиенты-стартеры — settings
autosave (C11), raw save (C3), enabled save (C12) — разделяют
`_settings_save_runtime` и мультиплексируются одной очередью
QueuedWorkerState (намерение I4).

Контроллер не владеет состоянием: state-объекты, рантаймы, счётчики
request_id и QTimer'ы живут на странице — поведенческие тесты создают
страницу через `__new__` и присваивают эти атрибуты напрямую. Вызовы
методов, которые тесты подменяют на экземпляре страницы, идут через
атрибут страницы (диспетчеризация через instance-словарь сохранена).
"""

from __future__ import annotations

from profile.profile_setup_loader import profile_save_result_keys
from profile.ui.profile_setup_controls import range_expression_from_controls
from settings.mode import is_preset_launch_method
from core.background.latest_value_worker_state import LatestValueWorkerState
from core.background.queued_worker_state import QueuedWorkerState
from utils.hidden_errors import hidden_error


def _page_module():
    """Модуль страницы через ленивый импорт.

    Разрывает циклический импорт со страницей и сохраняет monkeypatch-цели
    `profile.ui.profile_setup_page.*`: module-функции, `log`, `QTimer` и
    `InfoBar` патчатся тестами по пути модуля страницы и резолвятся здесь
    в момент вызова."""
    from profile.ui import profile_setup_page

    return profile_setup_page


def _enabled_save_target_from_operation(operation: dict) -> dict[str, str]:
    profile_key = str(operation.get("profile_key") or "").strip()
    if not profile_key:
        return {}
    return {
        "profile_key": profile_key,
        "filter_kind": str(operation.get("filter_kind") or ""),
        "filter_value": str(operation.get("filter_value") or ""),
    }


class ProfileSetupSaveController:
    """Stateless-оркестратор write-очереди и save-подсистем страницы."""

    def __init__(self, page) -> None:
        self._page = page

    def _profile_setup_write_is_running(self) -> bool:
        page = self._page
        if page._profile_setup_write_state_obj().start_scheduled:
            return True
        for attr in (
            "_list_file_save_runtime",
            "_settings_save_runtime",
            "_raw_profile_save_runtime",
            "_enabled_save_runtime",
            "_strategy_apply_runtime",
        ):
            runtime = page.__dict__.get(attr)
            if runtime is not None and runtime.is_running():
                return True
        if page._enabled_save_state_obj().start_scheduled:
            return True
        if page._list_file_save_state_obj().start_scheduled:
            return True
        return False

    @staticmethod
    def _profile_setup_write_operation_profile_key(operation: dict) -> str:
        """Профиль, в который пишет операция (ключ зафиксирован при щелчке)."""
        if str(operation.get("kind") or "") == "settings_save":
            request = operation.get("request")
            return str((request if isinstance(request, dict) else {}).get("profile_key") or "").strip()
        return str(operation.get("profile_key") or "").strip()

    @staticmethod
    def _profile_setup_write_operations_collide(previous: dict, queued: dict) -> bool:
        """Замещать в очереди можно только операцию над ТЕМ ЖЕ объектом.

        Операции разных профилей не замещают друг друга: иначе отложенная
        правка профиля A молча терялась, если следом шла правка профиля B.
        list_file_save-операции с разными (filter_kind, filter_value) пишут
        в разные файлы и тоже не замещаются."""
        if previous.get("kind") != queued.get("kind"):
            return False
        profile_key_of = ProfileSetupSaveController._profile_setup_write_operation_profile_key
        if profile_key_of(previous) != profile_key_of(queued):
            return False
        if str(queued.get("kind") or "") != "list_file_save":
            return True
        return all(
            str(previous.get(field) or "") == str(queued.get(field) or "")
            for field in ("filter_kind", "filter_value")
        )

    def _notify_other_profile_written(self, profile_key: str, change_kind: str, payload=None) -> None:
        """Запись ушла в профиль, который страница уже не показывает."""
        page = self._page
        key = str(profile_key or "").strip()
        if not key:
            return
        result_payload = (
            _page_module()._profile_setup_payload_and_apply_signature(payload)[0] if payload is not None else None
        )
        item = getattr(result_payload, "item", None)
        if item is not None:
            page._on_profile_changed_callback(key, change_kind, item)
        else:
            page._on_profile_changed_callback(key, change_kind)

    def _current_profile_reference(self) -> str:
        """Стабильная ссылка на открытый профиль — её и кладём в операцию.

        Ключ берётся в момент щелчка: к моменту выполнения страница может
        показывать уже другой профиль."""
        page = self._page
        return page._profile_result_reference(page.__dict__.get("_payload"), page._profile_key)

    def _is_current_profile_key(self, profile_key: str) -> bool:
        page = self._page
        key = str(profile_key or "").strip()
        if not key:
            return True
        item = getattr(page.__dict__.get("_payload"), "item", None)
        return key in {
            str(page._profile_key or "").strip(),
            str(getattr(item, "key", "") or "").strip(),
            self._current_profile_reference(),
        }

    def _queue_profile_setup_write_operation(self, operation: dict[str, object]) -> None:
        page = self._page
        queued = dict(operation)
        scheduled = page.__dict__.get("_scheduled_profile_setup_write_operation")
        if (
            page._profile_setup_write_state_obj().start_scheduled
            and isinstance(scheduled, dict)
            and page._profile_setup_write_operations_collide(scheduled, queued)
        ):
            page._scheduled_profile_setup_write_operation = queued
            return
        pending = page._profile_setup_write_state_obj().pending
        if pending and pending[-1] == queued:
            return
        if pending and page._profile_setup_write_operations_collide(pending[-1], queued):
            pending[-1] = queued
            return
        pending.append(queued)

    def _start_next_profile_setup_write_operation(self) -> bool:
        page = self._page
        if page.__dict__.get("_cleanup_in_progress"):
            return False
        if page._profile_setup_write_is_running():
            return False
        state = page._profile_setup_write_state_obj()
        operation = state.pop_next()
        if not operation:
            return False
        page._schedule_profile_setup_write_operation_start(dict(operation))
        return True

    def _schedule_next_profile_setup_write_operation_after_finish(
        self,
        request_attr: str,
        worker,
    ) -> tuple[bool, bool]:
        page = self._page
        accepted = False

        def _is_current_worker_finish(_runtime, finished_worker) -> bool:
            nonlocal accepted
            accepted = page._accept_current_profile_setup_worker_finished(request_attr, finished_worker)
            return accepted

        def _single_shot(delay: int, callback) -> None:
            try:
                _page_module().QTimer.singleShot(delay, callback)
            except Exception:
                hidden_error()
                callback()

        operation = page._profile_setup_write_state_obj().schedule_next_after_finish(
            worker,
            is_current_worker_finish=_is_current_worker_finish,
            single_shot=_single_shot,
            start=lambda pending: page._run_profile_setup_write_operation(dict(pending or {})),
            queue_item=page._queue_profile_setup_write_operation,
            is_cleanup_in_progress=lambda: bool(page.__dict__.get("_cleanup_in_progress", False)),
        )
        return accepted, operation is not None

    def _schedule_profile_setup_write_operation_start(self, operation: dict[str, object]) -> None:
        page = self._page
        queued = dict(operation or {})
        if page.__dict__.get("_cleanup_in_progress"):
            return
        state = page._profile_setup_write_state_obj()
        if state.start_scheduled:
            page._queue_profile_setup_write_operation(queued)
            return
        page._scheduled_profile_setup_write_operation = queued
        state.start_scheduled = True
        try:
            _page_module().QTimer.singleShot(0, page._run_profile_setup_write_operation)
        except Exception:
            hidden_error()
            page._run_profile_setup_write_operation()

    def _run_profile_setup_write_operation(self, operation: dict[str, object] | None = None) -> bool:
        page = self._page
        page._profile_setup_write_state_obj().start_scheduled = False
        if operation is None:
            operation = page.__dict__.get("_scheduled_profile_setup_write_operation")
        page._scheduled_profile_setup_write_operation = None
        operation = dict(operation or {})
        if page.__dict__.get("_cleanup_in_progress"):
            return False
        if page._profile_setup_write_is_running():
            page._queue_profile_setup_write_operation(operation)
            return False
        kind = str(operation.get("kind") or "")
        if kind == "list_file_save":
            page._pending_list_file_save = None
            request = _page_module()._normalized_list_file_save_request(operation)
            page._start_list_file_save_worker(
                request["profile_key"],
                request["text"],
                filter_kind=request["filter_kind"],
                filter_value=request["filter_value"],
            )
            return True
        if kind == "settings_save":
            page._pending_settings_save = None
            request = operation.get("request")
            page._start_settings_save_worker(dict(request if isinstance(request, dict) else {}))
            return True
        if kind == "raw_profile_save":
            page._pending_raw_profile_save = None
            page._start_raw_profile_save_worker(
                str(operation.get("profile_key") or ""),
                operation.get("text"),
            )
            return True
        if kind == "enabled_save":
            page._pending_enabled_save = None
            target = _enabled_save_target_from_operation(operation)
            if target and not self._is_current_profile_key(target["profile_key"]):
                page._start_enabled_save_worker(bool(operation.get("enabled")), target=target)
            else:
                page._start_enabled_save_worker(bool(operation.get("enabled")))
            return True
        if kind == "strategy_apply":
            page._pending_strategy_apply = None
            profile_key = str(operation.get("profile_key") or "").strip()
            if profile_key and not self._is_current_profile_key(profile_key):
                page._start_strategy_apply_worker(str(operation.get("strategy_id") or ""), profile_key=profile_key)
            else:
                page._start_strategy_apply_worker(str(operation.get("strategy_id") or ""))
            return True
        return False

    def _profile_setup_write_state_obj(self) -> QueuedWorkerState[dict[str, object]]:
        page = self._page
        state = page.__dict__.get("_profile_setup_write_state")
        runtime = page.__dict__.get("_settings_save_runtime")
        if state is None:
            pending = [
                dict(operation or {})
                for operation in list(page.__dict__.pop("_pending_profile_setup_write_operations", []) or [])
            ]
            start_scheduled = bool(page.__dict__.pop("_profile_setup_write_operation_start_scheduled", False))
            state = QueuedWorkerState(
                runtime,
                pending=pending,
                start_scheduled=start_scheduled,
            )
            page.__dict__["_profile_setup_write_state"] = state
        elif getattr(state, "runtime", None) is None and runtime is not None:
            state.runtime = runtime
        return state

    def _schedule_settings_autosave(self) -> None:
        page = self._page
        if page._loading or not page._profile_key or not is_preset_launch_method(page.launch_method):
            return
        if page._profile_is_only_template():
            return
        page._settings_save_timer.start()

    def _autosave_editable_settings(self) -> None:
        request = self._settings_autosave_request()
        if request is not None:
            self._page._request_settings_save(request)

    def _flush_settings_autosave_now(self) -> None:
        """Выполнить ждущее автосохранение сразу, пока поля и ключ ещё
        принадлежат открытому профилю (перед сменой профиля)."""
        page = self._page
        timer = page.__dict__.get("_settings_save_timer")
        try:
            if timer is None or not timer.isActive():
                return
            timer.stop()
        except Exception:
            hidden_error()
            return
        self._autosave_editable_settings()

    def _settings_autosave_request(self) -> dict | None:
        page = self._page
        if page._loading or not page._profile_key or not is_preset_launch_method(page.launch_method):
            return None
        filter_value = page._filter_value.text().strip()
        filter_enabled = bool(getattr(page._payload, "editable_filter_enabled", True))
        if filter_enabled and not filter_value:
            return None
        request = {
            "profile_key": page._profile_key,
            "filter_kind": page._current_filter_kind(),
            "filter_value": filter_value,
            "in_range": range_expression_from_controls(page._in_range_mode, page._in_range_value, default="x"),
            "out_range": range_expression_from_controls(page._out_range_mode, page._out_range_value, default="a"),
        }
        programs = page._programs_request()
        if programs is not None:
            request["programs"], request["programs_negated"] = programs
        payload = page.__dict__.get("_payload")
        if payload is not None and programs is not None and programs != (
            ",".join(getattr(payload, "programs", ()) or ()),
            bool(getattr(payload, "programs_negated", False)),
        ):
            return request
        if payload is not None and (
            str(getattr(payload, "editable_filter_kind", "") or "hostlist") == request["filter_kind"]
            and str(getattr(payload, "editable_filter_value", "") or "") == request["filter_value"]
            and str(getattr(payload, "in_range", "") or "x") == request["in_range"]
            and str(getattr(payload, "out_range", "") or "a") == request["out_range"]
        ):
            return None
        return request

    def _profile_writes_to_save_on_close(self) -> list[dict[str, object]]:
        """Всё, что ещё не легло в пресет, в порядке появления: запланированная
        операция, очередь, отложенные значения (только если их операции в
        очереди нет), затем самое свежее — ждущее автосохранение полей и
        текст списка. Для одного объекта остаётся последняя операция."""
        page = self._page
        operations: list[dict[str, object]] = []

        def _add(operation: dict[str, object], *, only_if_absent: bool = False) -> None:
            if not str(operation.get("kind") or ""):
                return
            if only_if_absent and any(
                self._profile_setup_write_operations_collide(previous, operation) for previous in operations
            ):
                return
            operations[:] = [
                previous for previous in operations
                if not self._profile_setup_write_operations_collide(previous, operation)
            ]
            operations.append(operation)

        scheduled = page.__dict__.get("_scheduled_profile_setup_write_operation")
        if isinstance(scheduled, dict):
            _add(dict(scheduled))
        try:
            for operation in page._profile_setup_write_state_obj().pending:
                _add(dict(operation or {}))
        except Exception:
            hidden_error()
        try:
            settings_pending = page._settings_save_state_obj().pending
            if isinstance(settings_pending, dict):
                _add({"kind": "settings_save", "request": dict(settings_pending)}, only_if_absent=True)
        except Exception:
            hidden_error()
        try:
            raw_pending = page._raw_profile_save_state_obj().pending
            if raw_pending:
                profile_key, raw_text = raw_pending
                _add(
                    {"kind": "raw_profile_save", "profile_key": str(profile_key or ""), "text": raw_text},
                    only_if_absent=True,
                )
        except Exception:
            hidden_error()
        try:
            enabled_pending = page._enabled_save_state_obj().pending
            target = dict(page.__dict__.get("_enabled_save_pending_target") or {})
            if enabled_pending is not None and target:
                _add({"kind": "enabled_save", "enabled": bool(enabled_pending), **target}, only_if_absent=True)
        except Exception:
            hidden_error()
        try:
            strategy_pending = str(page._strategy_apply_state_obj().pending or "").strip()
            strategy_key = str(page.__dict__.get("_strategy_apply_pending_profile_key") or "").strip()
            if strategy_pending and strategy_key:
                _add(
                    {"kind": "strategy_apply", "strategy_id": strategy_pending, "profile_key": strategy_key},
                    only_if_absent=True,
                )
        except Exception:
            hidden_error()
        timer = page.__dict__.get("_settings_save_timer")
        try:
            if timer is not None and timer.isActive():
                request = self._settings_autosave_request()
                if request is not None:
                    _add({"kind": "settings_save", "request": request})
        except Exception:
            hidden_error()
        try:
            if not bool(page.__dict__.get("_list_file_validation_has_error", False)) and page._profile_key:
                snapshot = page._unsaved_list_file_text()
                if snapshot is not None:
                    target_kind, target_value = page._list_file_target_filter()
                    _add(
                        {
                            "kind": "list_file_save",
                            "profile_key": self._current_profile_reference(),
                            "text": snapshot,
                            "filter_kind": target_kind,
                            "filter_value": target_value,
                        }
                    )
        except Exception:
            hidden_error()
        return operations

    def _save_profile_write_on_close(self, operation: dict[str, object]) -> None:
        """Синхронная запись при закрытии: тот же worker, но его run()
        выполняется прямо здесь — event loop уже не даст потоку завершиться."""
        page = self._page
        kind = str(operation.get("kind") or "")
        try:
            if kind == "settings_save":
                request = dict(operation.get("request") or {})
                worker = page.create_profile_settings_save_worker(
                    0,
                    profile_key=str(request.get("profile_key") or ""),
                    filter_kind=str(request.get("filter_kind") or ""),
                    filter_value=str(request.get("filter_value") or ""),
                    in_range=str(request.get("in_range") or ""),
                    out_range=str(request.get("out_range") or ""),
                    parent=None,
                )
            elif kind == "raw_profile_save":
                text = operation.get("text")
                if text is None:
                    # «Текущий текст редактора» — только для открытого профиля.
                    if not self._is_current_profile_key(str(operation.get("profile_key") or "")):
                        return
                    text = page._resolve_raw_profile_save_text(None)
                worker = page.create_profile_raw_text_save_worker(
                    0,
                    str(operation.get("profile_key") or ""),
                    str(text or ""),
                    parent=None,
                )
            elif kind == "enabled_save":
                worker = page.create_profile_enabled_save_worker(
                    0,
                    profile_key=str(operation.get("profile_key") or ""),
                    enabled=bool(operation.get("enabled")),
                    filter_kind=str(operation.get("filter_kind") or ""),
                    filter_value=str(operation.get("filter_value") or ""),
                    parent=None,
                )
            elif kind == "strategy_apply":
                worker = page.create_profile_strategy_apply_worker(
                    0,
                    profile_key=str(operation.get("profile_key") or ""),
                    strategy_id=str(operation.get("strategy_id") or ""),
                    parent=None,
                )
            elif kind == "list_file_save":
                request = _page_module()._normalized_list_file_save_request(operation)
                worker = page.create_profile_list_file_save_worker(
                    0,
                    request["profile_key"],
                    request["text"],
                    filter_kind=request["filter_kind"],
                    filter_value=request["filter_value"],
                    parent=None,
                )
            else:
                return
            if not self._profile_setup_write_operation_profile_key(operation):
                return
            worker.run()
        except Exception as exc:
            _page_module().log(
                f"{page.__class__.__name__}: не удалось сохранить профиль при закрытии ({kind}): {exc}",
                "ERROR",
            )

    def _request_settings_save(self, request: dict) -> None:
        page = self._page
        request = dict(request)
        if page._profile_setup_write_is_running():
            state = page._settings_save_state_obj()
            if state.pending == dict(request):
                return
            state.pending = request
            page._queue_profile_setup_write_operation({"kind": "settings_save", "request": request})
            return
        page._start_settings_save_worker(request)

    def _start_settings_save_worker(self, request: dict) -> None:
        page = self._page
        runtime = page._worker_runtime("_settings_save_runtime")
        page._settings_save_request_id += 1
        request_id = page._settings_save_request_id
        page._settings_save_runtime_profile_key = str(request.get("profile_key") or "")
        runtime.start_qthread_worker(
            worker_factory=lambda _runtime_request_id: page.create_profile_settings_save_worker(
                request_id,
                profile_key=str(request.get("profile_key") or ""),
                filter_kind=str(request.get("filter_kind") or ""),
                filter_value=str(request.get("filter_value") or ""),
                in_range=str(request.get("in_range") or ""),
                out_range=str(request.get("out_range") or ""),
                # Программы передаются, только если поле участвует (winws2): иначе вызов прежний.
                **(
                    {"programs": request.get("programs"), "programs_negated": bool(request.get("programs_negated"))}
                    if "programs" in request
                    else {}
                ),
                parent=page,
            ),
            on_loaded=page._on_settings_save_finished,
            on_failed=page._on_settings_save_failed,
            on_finished=page._on_settings_save_worker_finished,
            loaded_signal_name="saved",
        )

    def _on_settings_save_finished(self, request_id: int, saved_keys, payload=None) -> None:
        page = self._page
        if request_id != page._settings_save_request_id:
            return
        if page._settings_save_state_obj().has_pending():
            return
        old_saved_key, new_saved_key = profile_save_result_keys(saved_keys)
        requested_key = str(page.__dict__.get("_settings_save_runtime_profile_key") or "").strip()
        if not self._is_current_profile_key(requested_key):
            # Сохранены поля профиля, с которого уже ушли (флаш при смене
            # профиля): страницу не переключаем обратно, только список.
            self._notify_other_profile_written(new_saved_key or requested_key, "settings", payload)
            return
        payload, apply_signature = _page_module()._profile_setup_payload_and_apply_signature(payload)
        new_key = page._profile_result_reference(payload, new_saved_key)
        previous_key = str(page._profile_key or "").strip()
        old_key = old_saved_key or previous_key
        if new_key:
            page._profile_key = new_key
        if payload is None:
            page.reload_current_profile()
            page._emit_profile_changed(page._profile_key, "settings", old_profile_key=old_key)
            return
        if page.__dict__.get("_payload") is payload and (not new_key or new_key == previous_key):
            return
        page._payload = payload
        page._schedule_profile_setup_payload_apply(payload, apply_signature=apply_signature)
        page._emit_profile_changed(
            page._profile_key,
            "settings",
            getattr(payload, "item", None),
            old_profile_key=old_key,
        )

    def _on_settings_save_failed(self, request_id: int, error: str) -> None:
        page = self._page
        if request_id != page._settings_save_request_id:
            return
        if page._settings_save_state_obj().has_pending():
            return
        _page_module().log(f"{page.__class__.__name__}: не удалось сохранить настройки профиля: {error}", "ERROR")

    def _on_settings_save_worker_finished(self, worker) -> None:
        page = self._page
        accepted, scheduled = page._schedule_next_profile_setup_write_operation_after_finish(
            "_settings_save_request_id",
            worker,
        )
        if not accepted:
            return
        if scheduled:
            return
        pending = page._settings_save_state_obj().pending
        page._settings_save_state_obj().pending = None
        if pending:
            page._schedule_profile_setup_write_operation_start(
                {"kind": "settings_save", "request": dict(pending)}
            )

    def _settings_save_state_obj(self) -> LatestValueWorkerState:
        page = self._page
        state = page.__dict__.get("_settings_save_state")
        runtime = page.__dict__.get("_settings_save_runtime")
        if state is None:
            pending = page.__dict__.pop("_pending_settings_save", None)
            state = LatestValueWorkerState(
                runtime,
                empty_value=None,
                pending=pending,
            )
            page.__dict__["_settings_save_state"] = state
        elif getattr(state, "runtime", None) is None and runtime is not None:
            state.runtime = runtime
        return state

    def _resolve_raw_profile_save_text(self, raw_text) -> str:
        page = self._page
        if raw_text is not None:
            return str(raw_text or "")
        return page._current_raw_profile_text()

    def _request_raw_profile_save(self, profile_key: str, raw_text: str | None) -> None:
        page = self._page
        profile_key = str(profile_key or "").strip()
        if not profile_key:
            return
        if page._profile_setup_write_is_running():
            page._raw_profile_save_state_obj().pending = (profile_key, raw_text)
            page._queue_profile_setup_write_operation(
                {"kind": "raw_profile_save", "profile_key": profile_key, "text": raw_text}
            )
            return
        page._start_raw_profile_save_worker(profile_key, raw_text)

    def _start_raw_profile_save_worker(self, profile_key: str, raw_text: str | None) -> None:
        page = self._page
        runtime = page._worker_runtime("_raw_profile_save_runtime")
        page._raw_profile_save_request_id += 1
        request_id = page._raw_profile_save_request_id
        page._raw_profile_save_runtime_profile_key = str(profile_key or "")
        raw_text = page._resolve_raw_profile_save_text(raw_text)
        if page._raw_profile_save_button is not None:
            _page_module().set_widget_enabled_if_changed(page._raw_profile_save_button, False)
        runtime.start_qthread_worker(
            worker_factory=lambda _runtime_request_id: page.create_profile_raw_text_save_worker(
                request_id,
                profile_key,
                str(raw_text or ""),
                parent=page,
            ),
            on_loaded=page._on_raw_profile_save_finished,
            on_failed=page._on_raw_profile_save_failed,
            on_finished=page._on_raw_profile_save_worker_finished,
            loaded_signal_name="saved",
        )

    def _on_raw_profile_save_finished(self, request_id: int, saved_keys, payload=None) -> None:
        page = self._page
        if request_id != page._raw_profile_save_request_id:
            return
        if page._raw_profile_save_state_obj().has_pending():
            return
        old_saved_key, new_saved_key = profile_save_result_keys(saved_keys)
        requested_key = str(page.__dict__.get("_raw_profile_save_runtime_profile_key") or "").strip()
        if not self._is_current_profile_key(requested_key):
            self._notify_other_profile_written(new_saved_key or requested_key, "raw_profile", payload)
            return
        payload, apply_signature = _page_module()._profile_setup_payload_and_apply_signature(payload)
        previous_key = str(page._profile_key or "").strip()
        old_key = old_saved_key or previous_key
        new_key = page._profile_result_reference(payload, new_saved_key)
        if new_key:
            page._profile_key = new_key
        if payload is None:
            page.reload_current_profile()
            page._emit_profile_changed(page._profile_key, "raw_profile", old_profile_key=old_key)
        elif page.__dict__.get("_payload") is payload and (not new_key or new_key == previous_key):
            pass
        else:
            page._payload = payload
            page._schedule_profile_setup_payload_apply(payload, apply_signature=apply_signature)
            page._emit_profile_changed(
                page._profile_key,
                "raw_profile",
                getattr(payload, "item", None),
                old_profile_key=old_key,
            )
        _page_module().InfoBar.success(
            title="Profile сохранён",
            content="Текст profile обновлён только в текущем preset.",
            parent=page.window(),
        )

    def _on_raw_profile_save_failed(self, request_id: int, error: str) -> None:
        page = self._page
        if request_id != page._raw_profile_save_request_id:
            return
        if page._raw_profile_save_state_obj().has_pending():
            return
        if page._raw_profile_save_button is not None:
            _page_module().set_widget_enabled_if_changed(page._raw_profile_save_button, True)
        _page_module().log(f"{page.__class__.__name__}: не удалось сохранить сырой текст profile: {error}", "ERROR")
        _page_module().InfoBar.error(
            title="Ошибка",
            content=str(error),
            parent=page.window(),
        )

    def _on_raw_profile_save_worker_finished(self, worker) -> None:
        page = self._page
        accepted, scheduled = page._schedule_next_profile_setup_write_operation_after_finish(
            "_raw_profile_save_request_id",
            worker,
        )
        if not accepted:
            return
        if scheduled:
            return
        pending = page._raw_profile_save_state_obj().pending
        page._raw_profile_save_state_obj().pending = None
        if pending:
            profile_key, raw_text = pending
            page._schedule_profile_setup_write_operation_start(
                {
                    "kind": "raw_profile_save",
                    "profile_key": str(profile_key or ""),
                    "text": raw_text,
                }
            )

    def _raw_profile_save_state_obj(self) -> LatestValueWorkerState:
        page = self._page
        state = page.__dict__.get("_raw_profile_save_state")
        runtime = page.__dict__.get("_raw_profile_save_runtime")
        if state is None:
            pending = page.__dict__.pop("_pending_raw_profile_save", None)
            state = LatestValueWorkerState(
                runtime,
                empty_value=None,
                pending=pending,
            )
            page.__dict__["_raw_profile_save_state"] = state
        elif getattr(state, "runtime", None) is None and runtime is not None:
            state.runtime = runtime
        return state

    def _current_enabled_save_target(self) -> dict[str, str]:
        page = self._page
        try:
            filter_kind = page._current_filter_kind()
            filter_value = page._current_filter_value()
        except Exception:
            # Виджеты фильтра ещё не построены или уже удалены — берём
            # значения из payload открытого профиля.
            hidden_error()
            payload = page.__dict__.get("_payload")
            filter_kind = str(getattr(payload, "editable_filter_kind", "") or "")
            filter_value = str(getattr(payload, "editable_filter_value", "") or "")
        return {
            "profile_key": self._current_profile_reference(),
            "filter_kind": filter_kind,
            "filter_value": filter_value,
        }

    def _start_enabled_save_worker(self, enabled: bool, target: dict | None = None) -> None:
        page = self._page
        runtime = page._worker_runtime("_enabled_save_runtime")
        page._enabled_save_request_id += 1
        request_id = page._enabled_save_request_id
        # Профиль и фильтр — те, что были открыты при щелчке, а не те, что
        # открыты сейчас: отложенный переключатель уходил в чужой профиль.
        target = dict(target or {}) or self._current_enabled_save_target()
        if page._enabled_checkbox is not None and self._is_current_profile_key(target.get("profile_key", "")):
            _page_module().set_widget_enabled_if_changed(page._enabled_checkbox, False)
        page._enabled_save_runtime_enabled = bool(enabled)
        page._enabled_save_runtime_profile_key = str(target.get("profile_key") or "")
        runtime.start_qthread_worker(
            worker_factory=lambda _runtime_request_id: page.create_profile_enabled_save_worker(
                request_id,
                profile_key=str(target.get("profile_key") or ""),
                enabled=enabled,
                filter_kind=str(target.get("filter_kind") or ""),
                filter_value=str(target.get("filter_value") or ""),
                parent=page,
            ),
            on_loaded=page._on_enabled_save_finished,
            on_failed=page._on_enabled_save_failed,
            on_finished=page._on_enabled_save_worker_finished,
            loaded_signal_name="saved",
        )

    def _on_enabled_save_finished(self, request_id: int, profile_key: str, enabled: bool, payload=None) -> None:
        page = self._page
        if request_id != page._enabled_save_request_id:
            return
        if page._enabled_save_state_obj().has_pending():
            return
        requested_key = str(page.__dict__.get("_enabled_save_runtime_profile_key") or "").strip()
        if not self._is_current_profile_key(requested_key):
            # Запись ушла в профиль, открытый при щелчке; страница уже
            # показывает другой — его состояние не трогаем, а список профилей
            # уведомляем. Сравниваем с ЗАПРОШЕННЫМ ключом: включение шаблона
            # возвращает новый ключ.
            if page._enabled_checkbox is not None:
                _page_module().set_widget_enabled_if_changed(page._enabled_checkbox, True)
            self._notify_other_profile_written(profile_key or requested_key, "enabled" if enabled else "disabled", payload)
            return
        payload, apply_signature = _page_module()._profile_setup_payload_and_apply_signature(payload)
        old_key = str(page._profile_key or "").strip()
        new_key = page._profile_result_reference(payload, profile_key)
        if payload is not None:
            if page.__dict__.get("_payload") is payload and (not new_key or new_key == old_key):
                return
            if new_key:
                page._profile_key = new_key
            page._payload = payload
            page._schedule_profile_setup_payload_apply(payload, apply_signature=apply_signature)
            page._on_profile_changed_callback(
                page._profile_key,
                "enabled" if enabled else "disabled",
                getattr(payload, "item", None),
            )
            return
        if new_key and new_key != old_key:
            page._profile_key = new_key
            page.reload_current_profile()
            page._on_profile_changed_callback(page._profile_key, "enabled" if enabled else "disabled")
            return
        updated_item = page._apply_enabled_locally(enabled)
        if updated_item is None:
            page.reload_current_profile()
            page._on_profile_changed_callback(page._profile_key, "enabled" if enabled else "disabled")
            return
        page._on_profile_changed_callback(page._profile_key, "enabled" if enabled else "disabled", updated_item)

    def _on_enabled_save_failed(self, request_id: int, error: str) -> None:
        page = self._page
        if request_id != page._enabled_save_request_id:
            return
        if page._enabled_save_state_obj().has_pending():
            return
        if page._enabled_checkbox is not None:
            _page_module().set_widget_enabled_if_changed(page._enabled_checkbox, True)
        _page_module().log(f"{page.__class__.__name__}: не удалось изменить состояние профиля: {error}", "ERROR")
        # Переключатель уже стоит в новом положении, а в пресете — старое:
        # показываем состояние из файла, как после неудачной стратегии.
        page.reload_current_profile()

    def _on_enabled_save_worker_finished(self, worker) -> None:
        page = self._page
        accepted, scheduled = page._schedule_next_profile_setup_write_operation_after_finish(
            "_enabled_save_request_id",
            worker,
        )
        if not accepted:
            return
        page._enabled_save_runtime_enabled = None
        if scheduled:
            return
        pending = page._enabled_save_state_obj().pending
        page._enabled_save_state_obj().pending = None
        if pending is None:
            page.__dict__.pop("_enabled_save_pending_target", None)
            return
        target = dict(page.__dict__.get("_enabled_save_pending_target") or {})
        item = getattr(page.__dict__.get("_payload"), "item", None)
        if (
            item is not None
            and self._is_current_profile_key(target.get("profile_key", ""))
            and bool(getattr(item, "enabled", False)) == bool(pending)
        ):
            page.__dict__.pop("_enabled_save_pending_target", None)
            if page._enabled_checkbox is not None:
                _page_module().set_widget_enabled_if_changed(page._enabled_checkbox, True)
            return
        page._enabled_save_state_obj().pending = bool(pending)
        page._schedule_enabled_save_worker_start()

    def _schedule_enabled_save_worker_start(self) -> None:
        page = self._page
        state = page._enabled_save_state_obj()

        def _single_shot(delay: int, callback) -> None:
            try:
                _page_module().QTimer.singleShot(delay, callback)
            except Exception:
                hidden_error()
                callback()

        state.schedule_start(_single_shot, page._run_scheduled_enabled_save_worker_start)

    def _run_scheduled_enabled_save_worker_start(self) -> None:
        page = self._page
        pending = page._enabled_save_state_obj().take_pending_for_scheduled_start(
            cleanup_in_progress=page.__dict__.get("_cleanup_in_progress", False),
        )
        target = dict(page.__dict__.pop("_enabled_save_pending_target", None) or {})
        if pending is None:
            return
        item = getattr(page.__dict__.get("_payload"), "item", None)
        if (
            item is not None
            and self._is_current_profile_key(target.get("profile_key", ""))
            and bool(getattr(item, "enabled", False)) == bool(pending)
        ):
            if page._enabled_checkbox is not None:
                _page_module().set_widget_enabled_if_changed(page._enabled_checkbox, True)
            return
        enabled = bool(pending)
        if target and not self._is_current_profile_key(target.get("profile_key", "")):
            page._start_enabled_save_worker(bool(enabled), target=target)
        else:
            page._start_enabled_save_worker(bool(enabled))

    def _enabled_save_state_obj(self) -> LatestValueWorkerState:
        page = self._page
        state = page.__dict__.get("_enabled_save_state")
        runtime = page.__dict__.get("_enabled_save_runtime")
        if state is None:
            pending = page.__dict__.pop("_pending_enabled_save", None)
            start_scheduled = bool(page.__dict__.pop("_enabled_save_start_scheduled", False))
            state = LatestValueWorkerState(
                runtime,
                empty_value=None,
                pending=pending,
                start_scheduled=start_scheduled,
            )
            page.__dict__["_enabled_save_state"] = state
        elif getattr(state, "runtime", None) is None and runtime is not None:
            state.runtime = runtime
        return state
