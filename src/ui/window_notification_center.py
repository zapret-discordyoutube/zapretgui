from __future__ import annotations

import re
import time

from PyQt6.QtCore import Q_ARG, QMetaObject, QObject, Qt, QThread, QTimer, pyqtSlot

from app_notifications import advisory_notification, normalize_notification_payload, notification_action
from log.log import global_logger, log
from ui.accessibility import set_control_accessibility, set_state_text
from ui.given_commands import window_commands
from ui.section_commands import NoticeCommands
from core.background.latest_value_worker_state import LatestValueWorkerState
from core.background.one_shot_worker_runtime import OneShotWorkerRuntime
from core.background.queued_worker_state import QueuedWorkerState
from ui.window_notification_actions import WindowNotificationActionHandler, WindowNotificationRuntimeActions
from utils.hidden_errors import hidden_error


GLOBAL_ERROR_DEDUPE_WINDOW_MS = 15000

# Источник-«приёмник всего»: сюда попадает любая ERROR-строка лога, в том числе
# та, которую специализированный канал уже показал своим уведомлением.
GLOBAL_LOGGER_SOURCE = "global_logger"

# Служебные префиксы в начале текста: "[ERROR] ", "[AUTOFIX:cleanup_driver]".
# Ограничение по длине не даёт съесть осмысленный текст в скобках.
_SERVICE_PREFIX_RE = re.compile(r"^\[[^\[\]]{1,32}\]\s*")


class WindowNotificationCenter(QObject):
    """Единый центр показа верхнеуровневых системных уведомлений."""

    def __init__(
        self,
        parent,
        *,
        startup_state,
        runtime_actions: WindowNotificationRuntimeActions,
        create_open_url_worker,
        create_notification_action_worker,
        show_tray_notification,
        show_page,
        is_window_visible,
        is_window_minimized,
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._startup_state = startup_state
        self._runtime_actions = runtime_actions
        self._create_open_url_worker = create_open_url_worker
        self._create_notification_action_worker = create_notification_action_worker
        self._show_tray_notification = show_tray_notification
        self._show_page = show_page
        self._is_window_visible = is_window_visible
        self._is_window_minimized = is_window_minimized
        self._external_open_url_runtime = OneShotWorkerRuntime()
        self._notification_action_runtime = OneShotWorkerRuntime()
        self._notification_action_context: dict[int, dict[str, object]] = {}
        self._startup_notification_queue: list[dict] = []
        self._startup_notification_timer = QTimer(self)
        self._startup_notification_timer.setSingleShot(True)
        self._startup_notification_timer.timeout.connect(self.flush_startup_notification_queue)
        self._recent_signatures: dict[str, float] = {}
        self._recent_content_signatures: dict[str, float] = {}
        # slot → показанная плашка: в одном месте одно уведомление (app_notifications.notification_payload)
        self._slot_bars: dict[str, object] = {}
        self._action_handler = WindowNotificationActionHandler(
            notify=self.notify,
            runtime_actions=runtime_actions,
            show_page=self._show_page,
            open_url=self._request_external_open_url,
            request_disable_proxy=self._request_disable_proxy,
            request_browser_fix=self._request_browser_fix,
            request_hosts_foreign=self._request_hosts_foreign,
            request_close_foreign_winws=self._request_close_foreign_winws,
            request_install_package_update=self._request_install_package_update,
            request_disable_kaspersky_warning=self._request_disable_kaspersky_warning,
            request_disable_telega_warning=self._request_disable_telega_warning,
            request_windivert_autofix=self._request_windivert_autofix,
            request_windows_server_wlanapi_install=self._request_windows_server_wlanapi_install,
            request_launch_conflict_action=self._request_launch_conflict_action,
        )

    def register_global_error_notifier(self) -> None:
        """Подключает глобальные ERROR/CRITICAL логи к общему центру уведомлений."""
        try:
            if hasattr(global_logger, "set_ui_error_notifier"):
                global_logger.set_ui_error_notifier(self.enqueue_global_error_notification)
        except Exception as e:
            log(f"Ошибка подключения глобального error-notifier: {e}", "DEBUG")

    def enqueue_global_error_notification(self, message: str) -> None:
        text = str(message or "").strip()
        if not text:
            return
        if self._is_handled_global_error_notification(text):
            return

        self.notify_threadsafe(
            advisory_notification(
                level="error",
                title="Ошибка",
                content=text,
                source=GLOBAL_LOGGER_SOURCE,
                presentation="infobar",
                queue="immediate",
                duration=10000,
                dedupe_key=f"global_logger:{' '.join(text.split()).lower()}",
                dedupe_window_ms=GLOBAL_ERROR_DEDUPE_WINDOW_MS,
            )
        )

    @staticmethod
    def _strip_log_level_prefix(text: str) -> str:
        """Снимает служебные префиксы вида "[ERROR] " и "[AUTOFIX:action]".

        Их может быть несколько подряд: логгер добавляет уровень поверх текста,
        который уже нёс маркер автолечения.
        """
        stripped = str(text or "").strip()
        while True:
            trimmed = _SERVICE_PREFIX_RE.sub("", stripped, count=1).strip()
            if trimmed == stripped:
                return stripped
            stripped = trimmed

    @classmethod
    def _is_handled_global_error_notification(cls, message: str) -> bool:
        """Не дублирует ошибки, для которых уже есть отдельное UI-уведомление."""
        text = " ".join(cls._strip_log_level_prefix(message).split()).casefold()
        if not text:
            return False

        if text.startswith("preset содержит ссылки на отсутствующие файлы"):
            return True
        if text.startswith("- --") and "(ожидается:" in text:
            return True
        if text.startswith("... и еще ") and "файл" in text:
            return True
        if text.startswith("ошибка preset mode switch"):
            return True
        if text.startswith("ошибка асинхронного запуска dpi:"):
            return True
        if text.startswith("не удалось запустить пресет:"):
            return True

        return False

    def _called_from_own_thread(self) -> bool:
        """Вызван ли метод из потока окна, в котором живёт центр уведомлений."""
        try:
            return QThread.currentThread() is self.thread()
        except Exception:
            # Не удалось узнать поток — считаем его чужим: потерять уведомление
            # лучше, чем создать плашку не в том потоке.
            hidden_error()
            return False

    def notify_threadsafe(self, payload: dict | None) -> None:
        normalized = normalize_notification_payload(payload)
        if normalized is None:
            return

        try:
            QMetaObject.invokeMethod(
                self,
                "_notify_from_payload",
                Qt.ConnectionType.QueuedConnection,
                Q_ARG(object, dict(normalized)),
            )
        except Exception as exc:
            if self._called_from_own_thread():
                self._notify_in_window_thread(normalized)
                return
            # Из фонового потока показывать нельзя: лучше потерять уведомление,
            # чем подвесить программу.
            log(f"Уведомление из фонового потока не доставлено в поток окна: {exc}", "WARNING")

    @pyqtSlot(object)
    def _notify_from_payload(self, payload: object) -> None:
        self._notify_in_window_thread(payload if isinstance(payload, dict) else None)

    def notify_many(self, payloads: list[dict] | tuple[dict, ...] | None) -> None:
        for payload in payloads or ():
            self.notify(payload)

    def create_open_url_worker(self, request_id: int, *, url: str):
        return self._create_open_url_worker(request_id, url=url, parent=self)

    def _request_external_open_url(self, url: str) -> None:
        target = str(url or "").strip()
        if not target:
            return
        self._external_open_url_state_obj().request_or_start(
            target,
            self._start_external_open_url_worker,
        )

    def _start_external_open_url_worker(self, url: str) -> None:
        self._external_open_url_runtime.start_qthread_worker(
            worker_factory=lambda request_id: self.create_open_url_worker(request_id, url=url),
            on_loaded=self._on_external_open_url_finished,
            on_failed=self._on_external_open_url_failed,
            on_finished=self._on_external_open_url_worker_finished,
        )

    def _on_external_open_url_finished(self, request_id: int, result) -> None:
        if not self._external_open_url_runtime.is_current(request_id):
            return
        if self._external_open_url_state_obj().has_pending():
            return
        if getattr(result, "ok", False):
            return
        self._notify_external_open_url_error(str(getattr(result, "error", "") or ""))

    def _on_external_open_url_failed(self, request_id: int, error: str) -> None:
        if not self._external_open_url_runtime.is_current(request_id):
            return
        if self._external_open_url_state_obj().has_pending():
            return
        self._notify_external_open_url_error(str(error or ""))

    def _on_external_open_url_worker_finished(self, _worker) -> None:
        self._external_open_url_state_obj().schedule_pending_after_finish(
            _worker,
            is_current_worker_finish=self._is_current_worker_finish,
            single_shot=QTimer.singleShot,
            run_scheduled=self._run_scheduled_external_open_url_worker_start,
            cleanup_in_progress=self.__dict__.get("_cleanup_in_progress", False),
        )

    def _schedule_external_open_url_worker_start(self, url: str) -> None:
        target = str(url or "").strip()
        if not target:
            return
        self._external_open_url_state_obj().schedule_start(
            QTimer.singleShot,
            lambda value=target: self._run_scheduled_external_open_url_worker_start(value),
            cleanup_in_progress=self.__dict__.get("_cleanup_in_progress", False),
            pending_when_already_scheduled=target,
        )

    def _run_scheduled_external_open_url_worker_start(self, url: str = "") -> None:
        pending = str(
            self._external_open_url_state_obj().take_pending_for_scheduled_start(
                cleanup_in_progress=self.__dict__.get("_cleanup_in_progress", False)
            )
            or ""
        ).strip()
        target = pending or str(url or "").strip()
        if target:
            self._start_external_open_url_worker(target)

    def _notify_external_open_url_error(self, error: str) -> None:
        self.notify(
            advisory_notification(
                level="warning",
                title="Не удалось открыть ссылку",
                content=str(error or "Ссылка не была открыта."),
                source="notification.open_url",
                presentation="infobar",
                queue="immediate",
                duration=7000,
                dedupe_key="notification.open_url.failure",
            )
        )

    def create_notification_action_worker(self, request_id: int, *, action_name: str, action_fn):
        return self._create_notification_action_worker(
            request_id,
            action_name=action_name,
            action_fn=action_fn,
            parent=self,
        )

    def _request_disable_proxy(self, bar=None) -> None:
        self._request_notification_action(
            "disable_proxy",
            self._disable_proxy_action,
            bar=bar,
        )

    def _request_browser_fix(self, value: str, bar=None) -> None:
        text = str(value or "").strip()
        if not text:
            return
        self._request_notification_action("browser_fix", lambda: self._notice().run_browser_fix(text), bar=bar, context={"value": text})

    def _request_hosts_foreign(self, kind: str, value: str, bar=None) -> None:
        """Кнопки уведомления о чужих строках hosts: «Убрать эти строки» и «Оставить» (``hosts.foreign_blocks``)."""
        from hosts import foreign_blocks

        text = str(value or "").strip()
        if kind == foreign_blocks.ACTION_KEEP:
            self._request_notification_action(
                "browser_fix",
                lambda: (self._notice().keep_hosts_lines(text), "Эти строки hosts остаются, напоминаний о них больше не будет.", []),
                bar=bar,
                context={"value": text},
            )
            return
        names = [name for name in text.split(",") if name.strip()]
        if names:
            self._request_notification_action("browser_fix", lambda: self._notice().unblock_hosts(names), bar=bar, context={"value": text})

    def _request_close_foreign_winws(self, value: str, bar=None, *, start_after: bool = False) -> None:
        """«Закрыть другую копию»: чужой winws рядом с Zapret; start_after — после закрытия запустить Zapret снова."""
        pids = [part for part in str(value or "").split(",") if part.strip()]
        if not pids or self._runtime_actions.close_foreign_winws is None:
            return
        self._request_notification_action(
            "close_foreign_winws",
            lambda: self._runtime_actions.close_foreign_winws(",".join(pids)),
            bar=bar,
            context={"value": value, "start_after": bool(start_after)},
        )

    def _finish_close_foreign_winws(self, result, *, context: dict, bar=None) -> None:
        try:
            success, text, _buttons = result
        except (TypeError, ValueError):
            success, text = False, "действие не выполнено"
        start_after = bool(context.get("start_after")) and bool(success)
        tail = " Zapret запускается." if start_after else (" Обход Zapret работает один." if success else "")
        self._notify_browser_fix_result((success, str(text or "") + tail, []), bar=bar)
        start = self._runtime_actions.start_dpi
        if start_after and start is not None:
            try:
                start()
            except Exception as exc:
                log(f"Запуск после закрытия другой копии не удался: {exc}", "WARNING")

    def _request_install_package_update(self, value: str, bar=None) -> None:
        version = str(value or "").strip()
        if not version:
            return
        self.notify(
            advisory_notification(
                level="info",
                title="Обновление",
                content="Скачиваем пакет. Это может занять несколько минут.",
                source="update.package.progress",
                presentation="infobar",
                queue="immediate",
                duration=6000,
                dedupe_key=f"update.package.progress:{version}",
            )
        )
        self._request_notification_action(
            "install_package_update",
            lambda: self._notice().install_package_update(version),
            bar=bar,
            context={"value": version},
        )

    def _notify_install_package_update_result(self, result, *, bar=None) -> None:
        done, text = (bool(result[0]), str(result[1])) if isinstance(result, tuple) and len(result) == 2 else (False, "Не удалось установить обновление.")
        self.notify(
            advisory_notification(
                level="success" if done else "warning",
                title="Обновление установлено" if done else "Обновление не установлено",
                content=text,
                source="update.package.result",
                presentation="infobar",
                queue="immediate",
                duration=20000 if done else 30000,
            )
        )

    def _request_disable_kaspersky_warning(self, bar=None) -> None:
        self._request_notification_action(
            "disable_kaspersky_warning",
            self._disable_kaspersky_warning_action,
            bar=bar,
        )

    def _request_disable_telega_warning(self, bar=None) -> None:
        self._request_notification_action(
            "disable_telega_warning",
            self._disable_telega_warning_action,
            bar=bar,
        )

    def _request_windivert_autofix(self, action: str, bar=None) -> None:
        value = str(action or "").strip()
        if not value:
            return
        self._request_notification_action(
            "windivert_autofix",
            lambda: self._runtime_actions.execute_windivert_autofix(value),
            bar=bar,
            context={"action": value},
        )

    def _request_windows_server_wlanapi_install(self, bar=None) -> None:
        self._request_notification_action(
            "install_windows_server_wlanapi",
            self._runtime_actions.install_windows_server_wlanapi,
            bar=bar,
        )

    def _request_launch_conflict_action(self, request_id: int, close_conflicts: bool, bar=None) -> None:
        self._request_notification_action(
            "launch_conflict_resume",
            lambda: self._runtime_actions.prepare_launch_conflict_resolution(
                int(request_id or 0),
                close_conflicts=bool(close_conflicts),
            ),
            bar=bar,
            context={
                "request_id": int(request_id or 0),
                "close_conflicts": bool(close_conflicts),
            },
        )

    def _request_notification_action(self, action_name: str, action_fn, *, bar=None, context=None) -> None:
        request = (str(action_name or "").strip(), action_fn, bar, dict(context or {}))
        # Действия кнопок уведомлений независимы («Продолжить запуск», «Отключить
        # прокси»): каждое выполняется по очереди, ни одно не заменяет другое.
        state = self._notification_action_state_obj()
        state.start_or_queue(
            request,
            lambda value: self._run_notification_action_worker(*value),
            state.append,
        )

    def _run_notification_action_worker(self, action_name: str, action_fn, bar, context: dict[str, object]) -> None:
        def _worker_factory(request_id: int):
            self._notification_action_context[int(request_id)] = {
                "action_name": action_name,
                "bar": bar,
                **context,
            }
            return self.create_notification_action_worker(
                request_id,
                action_name=action_name,
                action_fn=action_fn,
            )

        self._notification_action_runtime.start_qthread_worker(
            worker_factory=_worker_factory,
            on_loaded=self._on_notification_action_finished,
            on_failed=self._on_notification_action_failed,
            on_finished=self._on_notification_action_worker_finished,
        )

    @staticmethod
    def _notice() -> NoticeCommands:
        """Кнопки уведомлений дают команды программы."""
        return NoticeCommands(window_commands())

    def _disable_proxy_action(self):
        return self._notice().disable_proxy()

    def _disable_kaspersky_warning_action(self) -> bool:
        return self._notice().disable_warning("kaspersky")

    def _disable_telega_warning_action(self) -> bool:
        return self._notice().disable_warning("telega")

    def _on_notification_action_finished(self, request_id: int, action_name: str, result) -> None:
        context = self._notification_action_context.pop(int(request_id), {})
        if not self._notification_action_runtime.is_current(request_id):
            return

        action = str(action_name or context.get("action_name") or "")
        bar = context.get("bar")
        if action == "disable_proxy":
            self._notify_disable_proxy_result(result, bar=bar)
        elif action == "browser_fix":
            self._notify_browser_fix_result(result, bar=bar)
        elif action == "close_foreign_winws":
            self._finish_close_foreign_winws(result, context=context, bar=bar)
        elif action == "install_package_update":
            self._notify_install_package_update_result(result, bar=bar)
        elif action == "disable_kaspersky_warning":
            self._notify_disable_warning_result(
                bool(result),
                bar=bar,
                product="Kaspersky",
                source="startup.kaspersky.action",
                success_content="Предупреждение о Kaspersky больше не будет показываться.",
                failure_content="Не удалось сохранить настройку для предупреждения о Kaspersky.",
                dedupe_key="startup.kaspersky.action.disable_warning",
            )
        elif action == "disable_telega_warning":
            self._notify_disable_warning_result(
                bool(result),
                bar=bar,
                product="Telega Desktop",
                source="startup.telega.action",
                success_content="Предупреждение о Telega Desktop больше не будет показываться.",
                failure_content="Не удалось сохранить настройку для предупреждения о Telega Desktop.",
                dedupe_key="startup.telega.action.disable_warning",
            )
        elif action == "windivert_autofix":
            self._notify_windivert_autofix_result(
                result,
                bar=bar,
                action=str(context.get("action") or ""),
            )
        elif action == "install_windows_server_wlanapi":
            self._notify_windows_server_wlanapi_install_result(result, bar=bar)
        elif action == "launch_conflict_resume":
            self._finish_launch_conflict_action(result, context=context, bar=bar)

    def _on_notification_action_failed(self, request_id: int, action_name: str, error: str) -> None:
        context = self._notification_action_context.pop(int(request_id), {})
        if not self._notification_action_runtime.is_current(request_id):
            return
        action = str(action_name or context.get("action_name") or "")
        bar = context.get("bar")
        if action == "disable_proxy":
            self._notify_disable_proxy_result((False, error), bar=bar)
        elif action in ("browser_fix", "close_foreign_winws"):
            self._notify_browser_fix_result((False, str(error or "действие не выполнено"), []), bar=bar)
        elif action == "disable_kaspersky_warning":
            self._notify_disable_warning_result(
                False,
                bar=bar,
                product="Kaspersky",
                source="startup.kaspersky.action",
                success_content="Предупреждение о Kaspersky больше не будет показываться.",
                failure_content="Не удалось сохранить настройку для предупреждения о Kaspersky.",
                dedupe_key="startup.kaspersky.action.disable_warning",
            )
        elif action == "disable_telega_warning":
            self._notify_disable_warning_result(
                False,
                bar=bar,
                product="Telega Desktop",
                source="startup.telega.action",
                success_content="Предупреждение о Telega Desktop больше не будет показываться.",
                failure_content="Не удалось сохранить настройку для предупреждения о Telega Desktop.",
                dedupe_key="startup.telega.action.disable_warning",
            )
        elif action == "install_windows_server_wlanapi":
            self._notify_windows_server_wlanapi_install_result((False, error), bar=bar)
        elif action == "windivert_autofix":
            self._notify_windivert_autofix_result(
                (False, error),
                bar=bar,
                action=str(context.get("action") or ""),
            )
        elif action == "launch_conflict_resume":
            self._finish_launch_conflict_action((False, error), context=context, bar=bar)

    def _on_notification_action_worker_finished(self, _worker) -> None:
        state = self._notification_action_state_obj()
        state.schedule_next_after_finish(
            _worker,
            is_current_worker_finish=self._is_current_worker_finish,
            single_shot=QTimer.singleShot,
            start=lambda value: self._run_notification_action_worker(*value),
            queue_item=state.append,
            is_cleanup_in_progress=lambda: bool(self.__dict__.get("_cleanup_in_progress", False)),
        )

    def _external_open_url_state_obj(self) -> LatestValueWorkerState:
        state = self.__dict__.get("_external_open_url_state")
        runtime = self.__dict__.get("_external_open_url_runtime")
        if state is None:
            pending = str(self.__dict__.pop("_external_open_url_pending", "") or "")
            start_scheduled = bool(self.__dict__.pop("_external_open_url_start_scheduled", False))
            state = LatestValueWorkerState(
                runtime,
                empty_value="",
                pending=pending,
                start_scheduled=start_scheduled,
            )
            self.__dict__["_external_open_url_state"] = state
        elif getattr(state, "runtime", None) is None and runtime is not None:
            state.runtime = runtime
        return state

    @property
    def _external_open_url_pending(self):
        return self._external_open_url_state_obj().pending

    @_external_open_url_pending.setter
    def _external_open_url_pending(self, value) -> None:
        self._external_open_url_state_obj().pending = str(value or "")

    @property
    def _external_open_url_start_scheduled(self) -> bool:
        return bool(self._external_open_url_state_obj().start_scheduled)

    @_external_open_url_start_scheduled.setter
    def _external_open_url_start_scheduled(self, value: bool) -> None:
        self._external_open_url_state_obj().start_scheduled = bool(value)

    def _notification_action_state_obj(self) -> QueuedWorkerState:
        state = self.__dict__.get("_notification_action_state")
        runtime = self.__dict__.get("_notification_action_runtime")
        if state is None:
            state = QueuedWorkerState(runtime)
            self.__dict__["_notification_action_state"] = state
        elif getattr(state, "runtime", None) is None and runtime is not None:
            state.runtime = runtime
        return state

    def _is_current_worker_finish(self, runtime, worker) -> bool:
        if self.__dict__.get("_cleanup_in_progress", False):
            return False
        request_id = getattr(worker, "_request_id", None)
        if request_id is None:
            current_worker = getattr(runtime, "worker", None)
            if current_worker is not None:
                return worker is current_worker
            return True
        try:
            return int(request_id) == int(getattr(runtime, "request_id", -1))
        except (TypeError, ValueError):
            return False

    def _notify_disable_proxy_result(self, result, *, bar=None) -> None:
        success, error = self._coerce_bool_message_result(result)
        if success:
            self._close_bar(bar)
        self.notify(
            advisory_notification(
                level="success" if success else "warning",
                title="Прокси отключен" if success else "Не удалось отключить прокси",
                content=(
                    "Ручной системный прокси был отключен."
                    if success else str(error or "Настройки прокси не были изменены.")
                ),
                source="startup.proxy.action",
                presentation="infobar",
                queue="immediate",
                duration=7000 if success else 10000,
                dedupe_key="startup.proxy.action",
            )
        )

    def _notify_browser_fix_result(self, result, *, bar=None) -> None:
        """Итог кнопки «исправить» из проверки после «Применить»; у ECH — кнопка «Вернуть как было»."""
        try:
            success, text, buttons = result
        except (TypeError, ValueError):
            success, text, buttons = False, "действие не выполнено", []
        if success:
            self._close_bar(bar)
        self.notify(
            advisory_notification(
                level="success" if success else "warning",
                title="Готово" if success else "Не получилось",
                content=str(text or ""),
                source="blockcheck.browser_fix",
                presentation="infobar",
                queue="immediate",
                duration=-1 if buttons else (10000 if success else 15000),
                buttons=list(buttons or ()),
                dedupe_key=f"blockcheck.browser_fix.{text}",
            )
        )

    def _notify_disable_warning_result(
        self,
        success: bool,
        *,
        bar=None,
        product: str,
        source: str,
        success_content: str,
        failure_content: str,
        dedupe_key: str,
    ) -> None:
        if success:
            self._close_bar(bar)
        _ = product
        self.notify(
            advisory_notification(
                level="success" if success else "warning",
                title="Напоминание отключено" if success else "Не удалось отключить напоминание",
                content=success_content if success else failure_content,
                source=source,
                presentation="infobar",
                queue="immediate",
                duration=5000 if success else 8000,
                dedupe_key=dedupe_key,
            )
        )

    def _notify_windivert_autofix_result(self, result, *, bar=None, action: str = "") -> None:
        ok, message = self._coerce_bool_message_result(result)
        self._close_bar(bar)
        self.notify(
            advisory_notification(
                level="success" if ok else "warning",
                title="Готово" if ok else "Не удалось",
                content=str(message or ""),
                source="launch.autofix",
                presentation="infobar",
                queue="immediate",
                duration=5000 if ok else 8000,
                dedupe_key=f"launch.autofix:{action}",
            )
        )

    def _notify_windows_server_wlanapi_install_result(self, result, *, bar=None) -> None:
        ok, message = self._coerce_bool_message_result(result)
        self._close_bar(bar)
        self.notify(
            advisory_notification(
                level="success" if ok else "warning",
                title="Компонент установлен" if ok else "Не удалось установить компонент",
                content=str(message or ""),
                source="launch.windows_server_wlanapi",
                presentation="infobar",
                queue="immediate",
                duration=-1 if ok else 10000,
                dedupe_key="launch.windows_server_wlanapi.install_result",
            )
        )

    def _finish_launch_conflict_action(self, result, *, context: dict[str, object], bar=None) -> None:
        ok, reason = self._coerce_bool_message_result(result)
        request_id = int(context.get("request_id") or 0)
        if ok:
            self._close_bar(bar)
            try:
                self._runtime_actions.continue_start_after_conflict_resolution(request_id)
            except Exception as exc:
                log(f"Не удалось продолжить запуск после конфликта: {exc}", "DEBUG")
                self._notify_launch_conflict_action_error()
            return

        self._close_bar(bar)
        if str(reason or "") == "kill_failed":
            self._notify_launch_conflict_kill_failed(request_id)
            return
        if str(reason or "") != "stale":
            self._notify_launch_conflict_action_error()

    def _notify_launch_conflict_kill_failed(self, request_id: int) -> None:
        self.notify(
            advisory_notification(
                level="warning",
                title="Не удалось закрыть процессы",
                content=(
                    "Некоторые конфликтующие процессы не удалось закрыть.\n"
                    "Запуск DPI может завершиться ошибкой."
                ),
                source="launch.conflicting_processes.kill_failed",
                presentation="infobar",
                queue="immediate",
                duration=-1,
                dedupe_key=f"launch.conflicting_processes.kill_failed:{int(request_id or 0)}",
                dedupe_window_ms=0,
                buttons=[
                    notification_action("launch_conflict_ignore_start", "Продолжить запуск", value=request_id),
                    notification_action("launch_conflict_cancel", "Отмена", value=request_id),
                ],
            )
        )

    def _notify_launch_conflict_action_error(self) -> None:
        self.notify(
            advisory_notification(
                level="warning",
                title="Не удалось продолжить запуск",
                content="Во время обработки конфликтующих процессов произошла ошибка.",
                source="launch.conflicting_processes.action",
                presentation="infobar",
                queue="immediate",
                duration=7000,
                dedupe_key="launch.conflicting_processes.action",
            )
        )

    @staticmethod
    def _coerce_bool_message_result(result) -> tuple[bool, str]:
        if isinstance(result, (tuple, list)) and result:
            ok = bool(result[0])
            message = str(result[1] if len(result) > 1 else "")
            return ok, message
        return bool(result), ""

    def _dismiss_slot(self, slot: str) -> None:
        """Ситуации больше нет: убрать её плашку и то, что ещё ждёт показа в очереди запуска."""
        if not slot:
            return
        self._startup_notification_queue = [
            item for item in self._startup_notification_queue if str(item.get("slot") or "") != slot
        ]
        self._close_bar(self._slot_bars.pop(slot, None))

    def _take_slot(self, slot: str, bar) -> None:
        """Новая плашка в этом месте заменяет прежнюю."""
        if not slot or bar is None:
            return
        previous = self._slot_bars.get(slot)
        if previous is not None and previous is not bar:
            self._close_bar(previous)
        self._slot_bars[slot] = bar

    @staticmethod
    def _close_bar(bar) -> None:
        try:
            if bar is not None:
                bar.close()
        except Exception:
            hidden_error()

    def notify(self, payload: dict | None) -> None:
        """Показывает уведомление. Вызывать можно из любого потока.

        Показ создаёт элементы окна и запускает таймеры Qt, а это разрешено
        только в потоке окна. Создание элемента окна из фонового потока на
        Windows ждёт ответа потока окна, который ответить не может, пока
        вызывающий держит GIL: программа встаёт целиком (так в 21.1.7.19
        зависло окно — уведомление пришло из фоновой задачи запуска). Поэтому
        вызов из чужого потока только ставит уведомление в очередь окна.
        """
        if not self._called_from_own_thread():
            self.notify_threadsafe(payload)
            return
        self._notify_in_window_thread(payload)

    def _notify_in_window_thread(self, payload: dict | None) -> None:
        normalized = normalize_notification_payload(payload)
        if normalized is None:
            return
        if normalized.get("dismiss"):
            self._dismiss_slot(str(normalized.get("slot") or ""))
            return

        try:
            log(
                "Notification received: "
                f"source={normalized.get('source', '')}, "
                f"level={normalized.get('level', '')}, "
                f"queue={normalized.get('queue', '')}",
                "⏱ STARTUP",
            )
        except Exception:
            hidden_error()

        if self._should_skip_duplicate(normalized):
            try:
                log(
                    f"Notification skipped as duplicate: source={normalized.get('source', '')}",
                    "⏱ STARTUP",
                )
            except Exception:
                hidden_error()
            return

        if self._show_tray_notification_if_needed(normalized):
            try:
                log(
                    f"Notification redirected to tray: source={normalized.get('source', '')}",
                    "⏱ STARTUP",
                )
            except Exception:
                hidden_error()
            return

        if self._should_enqueue_for_startup(normalized):
            self._enqueue(normalized)
            try:
                log(
                    "Notification queued until the window is ready and shown: "
                    f"source={normalized.get('source', '')}, "
                    f"queue_size={len(self._startup_notification_queue)}",
                    "⏱ STARTUP",
                )
            except Exception:
                hidden_error()
            self.schedule_startup_notification_queue()
            return

        self._present_notification(normalized)

    def can_show_startup_notification_now(self) -> bool:
        startup_state = self._startup_state
        if startup_state is None:
            return False
        if not bool(startup_state.post_init_ready):
            return False
        if not bool(startup_state.background_init_started):
            return False
        try:
            return bool(self._is_window_visible())
        except Exception:
            hidden_error()
            return False

    def schedule_startup_notification_queue(self, delay_ms: int = 0) -> None:
        if self._startup_notification_timer.isActive():
            return
        self._startup_notification_timer.start(max(0, int(delay_ms)))

    def flush_startup_notification_queue(self) -> None:
        startup_state = self._startup_state
        if startup_state is None:
            self.schedule_startup_notification_queue(300)
            return
        if not bool(startup_state.post_init_ready):
            self.schedule_startup_notification_queue(300)
            return
        if not bool(startup_state.background_init_started):
            self.schedule_startup_notification_queue(300)
            return
        if not self._is_window_visible():
            return
        if not self._startup_notification_queue:
            return

        payload = self._startup_notification_queue.pop(0)
        try:
            log(
                "Notification dequeued for display: "
                f"source={payload.get('source', '')}, "
                f"remaining={len(self._startup_notification_queue)}",
                "⏱ STARTUP",
            )
        except Exception:
            hidden_error()
        self._present_notification(payload)

        if self._startup_notification_queue:
            self.schedule_startup_notification_queue(900)

    def _is_window_hidden(self) -> bool:
        try:
            return not self._is_window_visible()
        except Exception:
            hidden_error()
            return False

    def _enqueue(self, payload: dict) -> None:
        """Ставит в очередь до показа окна. То же самое или занявшее то же место (slot) заменяет прежнее, а не копится."""
        slot = str(payload.get("slot") or "")
        words = ("source", "title", "content")
        self._startup_notification_queue = [
            item
            for item in self._startup_notification_queue
            if not (slot and str(item.get("slot") or "") == slot) and any(item.get(key) != payload.get(key) for key in words)
        ]
        self._startup_notification_queue.append(dict(payload))

    def _should_enqueue_for_startup(self, payload: dict) -> bool:
        # Скрытому окну плашка не строится: её никто не увидит (своё время она и так отсчитывает только с показа), а сборка
        # будит окно, чьи страницы Windows уже отдала диску, — в отчётах 22.0.1.143 это стоило 2–10 с остановки.
        if self._is_window_hidden():
            return True
        queue_mode = str(payload.get("queue") or "auto").lower()
        if queue_mode == "immediate":
            return False
        if queue_mode == "startup":
            return not self.can_show_startup_notification_now()

        source = str(payload.get("source") or "")
        if source.startswith(("startup.", "deferred.")):
            return not self.can_show_startup_notification_now()

        return False

    def _present_notification(self, payload: dict) -> None:
        presentation = str(payload.get("presentation") or "auto").lower()

        try:
            log(
                "Notification presenting: "
                f"source={payload.get('source', '')}, "
                f"presentation={presentation}",
                "⏱ STARTUP",
            )
        except Exception:
            hidden_error()

        self._show_infobar_notification(payload)

    def _show_infobar_notification(self, payload: dict) -> None:
        try:
            from qfluentwidgets import InfoBar as _InfoBar, InfoBarPosition as _IBPos, PushButton

            level = str(payload.get("level") or "warning").strip().lower()
            title = self._resolve_title(payload)
            content = str(payload.get("content") or "").strip()
            duration = int(payload.get("duration", 12000) or 12000)
            position = (
                _IBPos.TOP
                if str(payload.get("source") or "").startswith(("launch.", "global_logger"))
                else _IBPos.TOP_RIGHT
            )

            factory = {
                "success": _InfoBar.success,
                "info": _InfoBar.info,
                "error": _InfoBar.error,
                "warning": _InfoBar.warning,
            }.get(level, _InfoBar.warning)

            bar = factory(
                title=title,
                content=content,
                isClosable=True,
                position=position,
                duration=duration,
                parent=self._parent,
            )
            self._set_infobar_accessibility(bar, level=level, title=title, content=content)

            for action in payload.get("buttons") or []:
                button_text = str(action.get("text") or "").strip()
                if not button_text or bar is None:
                    continue

                callback = self._action_handler.build_action_callback(action, bar)
                if callback is None:
                    continue

                btn = PushButton(button_text)
                btn.setAutoDefault(False)
                btn.setDefault(False)
                self._set_infobar_action_button_accessibility(btn, action, button_text)

                def _wrap(_checked=False, _btn=btn, _callback=callback):
                    try:
                        _btn.setEnabled(False)
                        _callback()
                    finally:
                        _btn.setEnabled(True)

                btn.clicked.connect(_wrap)
                bar.addWidget(btn)
            self._take_slot(str(payload.get("slot") or ""), bar)
        except Exception as e:
            log(f"Не удалось показать InfoBar уведомление: {e}", "DEBUG")

    def _set_infobar_accessibility(self, bar, *, level: str, title: str, content: str) -> None:
        level_text = {
            "success": "Готово",
            "info": "Информация",
            "warning": "Предупреждение",
            "error": "Ошибка",
        }.get(str(level or "").strip().lower(), "Уведомление")
        title_text = str(title or "").strip()
        content_text = str(content or "").strip()
        if title_text:
            state_text = f"{level_text}: {title_text}"
        else:
            state_text = level_text
        if content_text:
            state_text = f"{state_text}. {content_text}"
        set_state_text(bar, state_text)
        set_control_accessibility(
            bar,
            name=state_text,
            description="Системное уведомление ZapretGUI.",
        )

    def _set_infobar_action_button_accessibility(self, button, action: dict, button_text: str) -> None:
        description = str(action.get("description") or "").strip()
        if not description:
            description = f"Выполняет действие уведомления: {button_text}."
        name = f"Действие уведомления: {button_text}"
        set_state_text(button, name)
        set_control_accessibility(
            button,
            name=name,
            description=description,
        )

    def _show_tray_notification_if_needed(self, payload: dict) -> bool:
        tray_title = str(payload.get("tray_title") or "").strip()
        tray_content = str(payload.get("tray_content") or "").strip()
        if not tray_title or not tray_content:
            return False

        if self._window_available_for_parenting():
            return False

        try:
            return bool(self._show_tray_notification(tray_title, tray_content))
        except Exception as e:
            log(f"Не удалось показать tray-уведомление: {e}", "DEBUG")
            return False

    def _window_available_for_parenting(self) -> bool:
        try:
            if not self._is_window_visible():
                return False
        except Exception:
            hidden_error()
            return False

        try:
            if self._is_window_minimized():
                return False
        except Exception:
            hidden_error()

        return True

    def _resolve_title(self, payload: dict) -> str:
        title = str(payload.get("title") or "").strip()
        if title:
            return title

        level = str(payload.get("level") or "info").strip().lower()
        return {
            "success": "Готово",
            "info": "Информация",
            "warning": "Предупреждение",
            "error": "Ошибка",
        }.get(level, "Уведомление")

    @classmethod
    def _content_dedupe_signature(cls, payload: dict) -> str:
        """Подпись по одному лишь тексту — общая для всех источников.

        Ключи ``dedupe_key`` включают имя источника, поэтому одна и та же
        ошибка, пришедшая и от специализированного канала, и от глобального
        логгера, ими не склеивается и показывается дважды.
        """
        text = cls._strip_log_level_prefix(str(payload.get("content") or ""))
        return " ".join(text.split()).casefold()

    def _should_skip_duplicate(self, payload: dict) -> bool:
        self._prune_old_signatures()

        dedupe_window_ms = int(payload.get("dedupe_window_ms", 1500) or 0)
        if dedupe_window_ms <= 0:
            return False

        signature = str(payload.get("dedupe_key") or "").strip()
        if not signature:
            signature = "|".join(
                [
                    str(payload.get("source") or ""),
                    str(payload.get("level") or ""),
                    str(payload.get("title") or ""),
                    " ".join(str(payload.get("content") or "").split()),
                ]
            ).lower()

        if not signature:
            return False

        now_ts = time.time()
        last_ts = float(self._recent_signatures.get(signature, 0.0) or 0.0)
        if last_ts and (now_ts - last_ts) < (dedupe_window_ms / 1000.0):
            return True

        content_signature = self._content_dedupe_signature(payload)
        # Проверка по тексту намеренно односторонняя: она гасит только эхо
        # глобального логгера. Обратное подавление стоило бы пользователю
        # специализированного уведомления с кнопками (например «Исправить»),
        # потому что уведомление логгера приходит без них.
        if content_signature and str(payload.get("source") or "") == GLOBAL_LOGGER_SOURCE:
            last_content_ts = float(self._recent_content_signatures.get(content_signature, 0.0) or 0.0)
            if last_content_ts and (now_ts - last_content_ts) < (dedupe_window_ms / 1000.0):
                return True

        self._recent_signatures[signature] = now_ts
        if content_signature:
            self._recent_content_signatures[content_signature] = now_ts
        return False

    def _prune_old_signatures(self) -> None:
        cutoff = time.time() - 30.0
        for registry in (self._recent_signatures, self._recent_content_signatures):
            if not registry:
                continue
            stale_keys = [key for key, ts in registry.items() if ts < cutoff]
            for key in stale_keys:
                registry.pop(key, None)
