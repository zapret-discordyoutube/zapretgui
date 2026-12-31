from __future__ import annotations

from dataclasses import dataclass
import os
from time import monotonic as _monotonic
from typing import Callable

from log.log import log
from profile.launch_validation import PROGRAM_CLOSES, launch_trouble_level
from settings.mode import ENGINE_WINWS2, is_orchestra_launch_method, is_preset_launch_method
from winws_runtime.health.installation_preflight import check_installation_before_launch
from winws_runtime.health.process_health_check import (
    diagnose_startup_error,
    publish_startup_diagnosis,
)
from winws_runtime.engine.process_control import LATE_EXIT_WAIT_SECONDS
from winws_runtime.health.startup_error_diagnosis import refused_by_antivirus
from winws_runtime.runners.engine_spawn import starts_forbidden
from winws_runtime.runtime.sync_shutdown import shutdown_runtime_sync
from utils.atomic_text import read_preset_file_text
from utils.hidden_errors import hidden_error


STARTUP_AUTOSTART_STABLE_WINDOW_SECONDS = 0.35


def _log_game_protection() -> None:
    """Удачный запуск рядом с работающей защитой игр — тоже факт: по нему видно, какая из них обходу не мешает."""
    try:
        from winws_runtime.health.game_protection import running_game_protection

        protection = running_game_protection()
    except Exception:
        hidden_error()
        return
    if protection:
        log(f"Обход запустился при работающей защите игр: {', '.join(protection)}", "INFO")


def ensure_required_files_fast(*, active_preset_path: str = "") -> bool:
    from lists.file_manager import ensure_required_files_fast as _ensure_required_files_fast

    return bool(_ensure_required_files_fast(active_preset_path=active_preset_path))


@dataclass(frozen=True)
class PresetLaunchResult:
    success: bool
    error_message: str = ""
    selected_mode: object = None
    pid: int | None = None


class PresetLaunchService:
    """Отдельный слой запуска preset-а.

    UI-worker только запускает этот сервис в фоне. Сам сервис решает порядок:
    проверить preset, остановить старый процесс, подготовить файлы и вызвать runner.
    """

    def __init__(
        self,
        *,
        selected_mode,
        launch_method,
        runtime_feature,
        runtime_api,
        startup_autostart: bool = False,
        progress_callback: Callable[[str], None] | None = None,
    ) -> None:
        self.selected_mode = selected_mode
        self.launch_method = launch_method
        self._runtime_feature = runtime_feature
        self.launch_runtime_api = runtime_api
        self._startup_autostart = bool(startup_autostart)
        self._progress_callback = progress_callback
        self.last_error_message = ""
        self.started_pid: int | None = None
        self._started_at = _monotonic()

    def _progress(self, message: str) -> None:
        callback = self._progress_callback
        if callable(callback):
            callback(str(message or ""))

    def _result(self, success: bool, error_message: str = "") -> PresetLaunchResult:
        # итог запуска в любом режиме — в автоотчёт (reports.features: пресет, причина, время, смена пресета)
        from reports import features

        if success or not starts_forbidden():  # запуск, отменённый выходом из программы, — не неудача
            features.launch(
                str(self.launch_method or ""),
                self.selected_mode,
                success=bool(success),
                error=str(error_message or ""),
                seconds=_monotonic() - self._started_at,
                autostart=self._startup_autostart,
            )
        return PresetLaunchResult(
            success=bool(success),
            error_message=str(error_message or "").strip(),
            selected_mode=self.selected_mode,
            pid=self.started_pid,
        )

    def _fail(self, message: str, *, progress_message: str | None = None) -> PresetLaunchResult:
        text = str(message or "").strip() or "Не удалось запустить DPI"
        self.last_error_message = text
        self._progress(progress_message if progress_message is not None else text)
        return self._result(False, text)

    def _get_winws_exe(self) -> str:
        from settings.mode import exe_path_for_launch_method

        return exe_path_for_launch_method(self.launch_method)

    def _configure_runner_runtime_callbacks(self, runner) -> None:
        configurator = getattr(runner, "configure_runtime_callbacks", None)
        if not callable(configurator):
            return

        def _publish_runner_failure(*, launch_method: str, error: str = "") -> None:
            try:
                self._runtime_feature.events.publish_runner_failure(
                    launch_method=launch_method,
                    error=error,
                )
            except Exception:
                hidden_error()
                return

        def _notify_launch_error(message: str) -> None:
            try:
                self._runtime_feature.events.publish_launch_error(str(message or ""))
            except Exception:
                hidden_error()
                return

        def _publish_active_preset_content_changed(path: str) -> None:
            normalized_path = str(path or "").strip()
            if not normalized_path:
                return
            try:
                self._runtime_feature.events.publish_active_preset_content_changed(normalized_path)
            except Exception:
                hidden_error()
                return

        def _publish_unexpected_process_exit() -> None:
            try:
                # Callback вызывается exit-watcher потоком. Чтение post-mortem
                # файла остаётся здесь, а UI получает готовое решение.
                from winws_runtime.health.post_mortem import resolve_unexpected_exit

                resolution = resolve_unexpected_exit()
                self._runtime_feature.events.publish_unexpected_process_exit(resolution)
            except Exception:
                hidden_error()
                return

        configurator(
            transition_in_progress=self._runtime_feature.objects.transition_pipeline_in_progress,
            runner_failure=_publish_runner_failure,
            launch_error=_notify_launch_error,
            active_preset_content_changed=_publish_active_preset_content_changed,
            unexpected_process_exit=_publish_unexpected_process_exit,
        )

    def _extract_preset_launch_input(self) -> tuple[bool, str]:
        mode_param = self.selected_mode
        if (
            isinstance(mode_param, dict)
            and mode_param.get("is_preset_file")
            and is_preset_launch_method(self.launch_method)
        ):
            return True, str(mode_param.get("preset_path") or "").strip()
        return False, ""

    def _resolve_startup_preset_snapshot_if_needed(self) -> PresetLaunchResult | None:
        if not (
            self._startup_autostart
            and is_preset_launch_method(self.launch_method)
            and (self.selected_mode is None or self.selected_mode == "default")
        ):
            return None

        try:
            snapshot = self._runtime_feature.dependencies.presets_feature.get_launch_snapshot(
                self.launch_method,
                require_filters=False,
            )
            self.selected_mode = snapshot.to_selected_mode()
            return None
        except Exception as e:
            message = f"Не удалось подготовить стартовый preset для {self.launch_method}: {e}"
            log(message, "ERROR")
            return self._fail(message)

    def _recover_replaced_preset_path(self, preset_path: str) -> str:
        """Выбранный пресет мог переехать между его выбором и запуском: путь выбирается заново.

        После обновления программа заменяет копию встроенного пресета новой версией
        (``presets.file_service.refresh_outdated_builtin_overrides``): копия пользователя
        уходит в ``presets/replaced`` и удаляется, дальше работает встроенный пресет.
        Автозапуск мог взять путь к копии до замены — тогда файла уже нет, и запуск
        падал на чтении. Путь запрашивается заново один раз, и подменяется он только
        тем же пресетом (по имени файла): подставлять человеку другой пресет нельзя.
        Любая неудача оставляет прежний путь, и запуск идёт как раньше.
        """
        path = str(preset_path or "").strip()
        if not path or os.path.exists(path):
            return path
        try:
            snapshot = self._runtime_feature.dependencies.presets_feature.get_launch_snapshot(
                self.launch_method,
                require_filters=False,
            )
            new_path = str(snapshot.preset_path)
            same_preset = (
                str(snapshot.preset_file_name or "").strip().casefold() == os.path.basename(path).casefold()
            )
        except Exception as exc:
            log(f"Пресет не найден по прежнему пути, заново выбрать его не удалось: {exc}", "WARNING")
            return path
        if not same_preset or not os.path.exists(new_path):
            return path
        log(f"Пресет переехал (замена встроенным): {path} -> {new_path}", "INFO")
        if isinstance(self.selected_mode, dict):
            self.selected_mode = {**self.selected_mode, "preset_path": new_path}
        return new_path

    def _validate_preset_before_stop(self, *, is_preset_file: bool, preset_path: str, skip_stop: bool) -> bool:
        if not is_preset_file or not preset_path or skip_stop:
            return True
        # поиск прежнего движка и подготовка списков длятся секунды: копию могли заменить встроенным пресетом и за это
        # время (отчёт 22.0.1.140)
        preset_path = self._recover_replaced_preset_path(preset_path)
        try:
            from profile.launch_validation import NO_ENABLED_PROFILES, preset_has_enabled_profiles_for_launch
            from platforms import current as current_platform

            try:
                preset_text = read_preset_file_text(preset_path)
            except Exception as e:
                self.last_error_message = f"Ошибка чтения preset: {e}"
                self._progress(self.last_error_message)
                return False

            if not preset_has_enabled_profiles_for_launch(self.launch_method, preset_text):
                message = NO_ENABLED_PROFILES
                log(message, "INFO")
                self.last_error_message = message
                self._progress(message)
                return False

            runner = current_platform().engine.runner(self._get_winws_exe())
            self._configure_runner_runtime_callbacks(runner)
            if hasattr(runner, "validate_preset_file"):
                ok, report = runner.validate_preset_file(preset_path)
                if ok:
                    return True

                lines = (report or "").splitlines()
                if lines:
                    log(lines[0], "❌ ERROR")
                    for extra in lines[1:]:
                        if extra.strip():
                            log(extra, "INFO")
                    short = lines[0].strip()
                else:
                    short = "Некорректный preset файл"

                self.last_error_message = short
                self._progress(short)
                return False
        except Exception as e:
            # Проверка сама упала: неизвестно, запустится ли новый пресет.
            # Останавливать работающий DPI вслепую нельзя — пользователь
            # остался бы вообще без обхода. Прежний процесс работает дальше.
            message = f"Не удалось проверить пресет перед переключением: {e}"
            log(message, "WARNING")
            self.last_error_message = message
            self._progress(message)
            return False
        return True

    def _has_previous_process(self) -> bool:
        try:
            return bool(self.launch_runtime_api.has_residual_processes(silent=True))
        except Exception as e:
            log(f"Не удалось проверить предыдущий процесс перед стартом: {e}", "DEBUG")
            return False

    def _stop_previous_process_if_needed(self, *, skip_stop: bool, process_running: bool | None = None) -> None:
        process_running = self._has_previous_process() if process_running is None else bool(process_running)
        if (not process_running) or skip_stop:
            return

        self._progress("Останавливаем предыдущий процесс...")
        # Остановка подтверждается сигналом Windows о выходе процесса, поэтому
        # пауз после неё нет: если процесс не вышел, это ошибка, а не повод
        # подождать ещё.
        shutdown_result = shutdown_runtime_sync(
            runtime_feature=self._runtime_feature,
            reason=f"preset_launch_service_prelaunch:{self.launch_method}",
            include_cleanup=False,
            cleanup_services=False,
            update_runtime_state=False,
            keep_runner=True,
            late_exit_wait=LATE_EXIT_WAIT_SECONDS,
        )
        if shutdown_result.still_running:
            log("⚠️ Предыдущий процесс winws не остановился", "WARNING")

    def _hand_over_running_engine(self, *, is_preset_file: bool, preset_path: str) -> PresetLaunchResult | None:
        """Работающий движок, которого программа не запускала, — заменить без разрыва.

        Zapret 2 умеет работать вдвоём на время передачи (``--wf-dup-check=0``):
        свой движок стартует из пресета рядом, прежний гасится после. ``None``
        — так нельзя (Zapret 1, движок не принят, нет пресета): обычный путь
        «остановить и запустить».
        """
        if not is_preset_file or not preset_path:
            return None
        payload = self._resolve_presets_payload()
        if payload is None:
            return None
        preset_path, strategy_name = payload
        from platforms import current as current_platform

        runner = current_platform().engine.runner(self._get_winws_exe())
        adopt = getattr(runner, "adopt_running_engine", None)
        if not callable(adopt) or not adopt():
            return None
        self._configure_runner_runtime_callbacks(runner)
        self._progress("Передача работы новому движку...")
        if not runner.switch_preset_file_fast(preset_path, strategy_name):
            log("Передача без разрыва не удалась: прежний движок работает дальше", "WARNING")
            reason = str(getattr(runner, "last_error", "") or "")
            if refused_by_antivirus(reason):
                # остановить прежний движок — оставить человека без обхода: новый антивирус не пустит и во второй раз
                # (отчёт 22.0.1.126)
                self.last_error_message = f"{reason.rstrip('.')}. Обход пока держит прежний движок"
                self._progress(self.last_error_message)
                return self._result(False, self.last_error_message)
            return None
        runner.stop_extra_adopted_engines()
        try:
            snapshot = runner.get_runner_state_snapshot()
            pid = getattr(snapshot, "pid", None)
            self.started_pid = pid if isinstance(pid, int) else None
        except Exception:
            hidden_error()
            self.started_pid = None
        log(f"Пресет '{strategy_name}' принят без разрыва обхода", "✅ SUCCESS")
        return self._result(True, "")

    def _resolve_presets_payload(self) -> tuple[str, str] | None:
        mode_param = self.selected_mode
        if not (isinstance(mode_param, dict) and mode_param.get("is_preset_file")):
            log(f"Ожидался preset файл для {self.launch_method}: {type(mode_param)}", "❌ ERROR")
            self.last_error_message = "Для режима профилей нужен preset файл"
            self._progress("❌ Для режима профилей нужен preset файл")
            return None

        preset_path = str(mode_param.get("preset_path", "") or "").strip()
        strategy_name = str(mode_param.get("name", "Пресет") or "Пресет")

        log(f"Запуск из preset файла: {preset_path}", "INFO")

        if not preset_path:
            log("Путь к preset файлу не указан", "❌ ERROR")
            self.last_error_message = "Не указан путь к preset файлу"
            self._progress("❌ Ошибка: не указан путь к preset файлу")
            return None

        preset_path = self._recover_replaced_preset_path(preset_path)
        if not os.path.exists(preset_path):
            log(f"Preset файл не найден: {preset_path}", "❌ ERROR")
            self.last_error_message = f"Preset файл не найден: {preset_path}"
            self._progress("❌ Preset файл не найден")
            return None

        return preset_path, strategy_name

    def _start_presets_with_runner(self, preset_path: str, strategy_name: str) -> bool:
        from platforms import current as current_platform

        runner = current_platform().engine.runner(self._get_winws_exe())
        self._configure_runner_runtime_callbacks(runner)
        start_kwargs = {}
        if self._startup_autostart:
            start_kwargs["_stable_start_window_seconds"] = STARTUP_AUTOSTART_STABLE_WINDOW_SECONDS
        success = runner.start_from_preset_file(preset_path, strategy_name, **start_kwargs)

        if success:
            try:
                snapshot = runner.get_runner_state_snapshot()
                pid = getattr(snapshot, "pid", None)
                self.started_pid = pid if isinstance(pid, int) else None
            except Exception:
                hidden_error()
                self.started_pid = None
            log(f"Пресет '{strategy_name}' успешно запущен", "✅ SUCCESS")
            return True

        details = str(getattr(runner, "last_error", "") or "").strip()
        short = (details.splitlines()[0].strip() if details else "")
        if short:
            log(f"Не удалось запустить пресет: {short}", launch_trouble_level(short))
            self.last_error_message = short
            self._progress(f"❌ {short}")
        else:
            log("Не удалось запустить пресет", "❌ ERROR")
            self.last_error_message = "Не удалось запустить пресет (см. логи)"
            self._progress("❌ Не удалось запустить пресет. Проверьте логи")
        return False

    def _start_preset_mode(self) -> bool:
        try:
            payload = self._resolve_presets_payload()
            if payload is None:
                return False
            preset_path, strategy_name = payload
            return self._start_presets_with_runner(preset_path, strategy_name)

        except Exception as e:
            exe_path = self._get_winws_exe()
            summary = publish_startup_diagnosis(diagnose_startup_error(e, exe_path))
            log(summary, "❌ ERROR")
            self.last_error_message = summary
            self._progress(summary)
            return False

    def _orchestra_handoff_possible(self) -> bool:
        """Движок работает, но не у этого оркестратора: его можно сменить без перерыва обхода."""
        if not is_orchestra_launch_method(self.launch_method):
            return False
        try:
            runner = self._runtime_feature.dependencies.orchestra_feature.ensure_runner()
            if runner.is_running():
                return False
            runner.handoff = True
            return True
        except Exception as e:
            log(f"Передача движка без перерыва недоступна: {e}", "DEBUG")
            return False

    def _start_orchestra(self) -> bool:
        try:
            log("Запуск оркестратора...", "INFO")

            runner = self._runtime_feature.dependencies.orchestra_feature.ensure_runner()
            handoff = bool(getattr(runner, "handoff", False))

            from winws_runtime.health.game_protection import is_filter_refusal
            from winws_runtime.runners.spawn_failure import is_leaving_driver

            attempts = 2  # отказ Windows принять фильтры вторая попытка не лечит: его ждёт protection_wait
            for attempt in range(1, attempts + 1):
                if runner.start():
                    log("Оркестратор успешно запущен", "✅ SUCCESS")
                    runner.handoff = False
                    # the engine the file update left running hands over now: the new one is already up
                    from winws_runtime.runtime.system_ops import stop_moved_engines_runtime, stop_previous_engines_runtime
                    from winws_runtime.runtime.process_probe import moved_engine_paths

                    handed_over = handoff or bool(moved_engine_paths())
                    if handoff:
                        new_pid = int(getattr(runner.running_process, "pid", 0) or 0)
                        log("Новый движок работает — прежний останавливается", "INFO")
                        stop_previous_engines_runtime(new_pid)
                    else:
                        stop_moved_engines_runtime()
                    if not handed_over:
                        # the bypass was off before this start: connections the browsers opened meanwhile hang
                        from winws_runtime.runtime.stale_connections import reset_browser_connections

                        reset_browser_connections()
                    return True

                start_reason = str(getattr(runner, "last_start_error", "") or "").strip()
                if attempt < attempts and not is_filter_refusal(start_reason) and not starts_forbidden():
                    if "уже работает другой" in start_reason:
                        # прежний движок не остановлен (22.0.1.7 после обновления движка, 2026-12-19): он
                        # останавливается — свой и отодвинутый обновлением, — и запуск повторяется
                        from winws_runtime.runtime.process_probe import leaving_engine_pids
                        from winws_runtime.runtime.system_ops import stop_previous_engines_runtime

                        log("Прежний движок мешает запуску — останавливаем его и пробуем снова", "WARNING")
                        stop_previous_engines_runtime(0)
                        # завершённый движок, которого Windows не закрывает, не остановить: новый запускается рядом
                        runner.handoff = bool(leaving_engine_pids())
                    elif handoff and is_leaving_driver((getattr(runner, "last_exit_info", None) or {}).get("exit_code")):
                        # драйвер выгружают, а держит его прежний движок: рядом с ним новый не запустится
                        from winws_runtime.engine.driver import wait_leaving_drivers
                        from winws_runtime.runtime.system_ops import stop_previous_engines_runtime

                        log("Драйвер обхода выгружается, его держит прежний движок — останавливаем его", "INFO")
                        stop_previous_engines_runtime(0)
                        wait_leaving_drivers()
                        handoff = runner.handoff = False
                    if start_reason:
                        log(
                            f"Оркестратор не стартовал (попытка {attempt}/{attempts}): {start_reason}. Повторяем...",
                            "INFO",  # итог скажет последняя попытка
                        )
                    else:
                        log(
                            f"Оркестратор не стартовал (попытка {attempt}/{attempts}). Повторяем...",
                            "INFO",
                        )
                    continue

                if starts_forbidden():
                    log(PROGRAM_CLOSES, "INFO")
                    self.last_error_message = PROGRAM_CLOSES
                    return False
                if start_reason:
                    log(f"Не удалось запустить оркестратор: {start_reason}", "❌ ERROR")
                    # причину видит человек, и по её коду (0x8032000A) программа ждёт конца игры с защитой
                    self.last_error_message = f"Не удалось запустить оркестратор: {start_reason}"
                else:
                    log("Не удалось запустить оркестратор", "❌ ERROR")

                try:
                    exit_info = getattr(runner, "last_exit_info", None) or {}
                    config_path = str(exit_info.get("config_path") or "").strip()
                    command = exit_info.get("command") or []
                    recent_output = exit_info.get("recent_output") or []

                    if config_path:
                        log(f"Диагностика старта: конфиг={config_path}", "INFO")
                    if command:
                        cmd_preview = " ".join(str(x) for x in command)
                        if len(cmd_preview) > 500:
                            cmd_preview = cmd_preview[:500] + " ..."
                        log(f"Диагностика старта: команда={cmd_preview}", "INFO")

                    if recent_output:
                        log(f"Диагностика старта: последние строки {ENGINE_WINWS2}:", "INFO")
                        for line in recent_output[-6:]:
                            clean = str(line or "").strip()
                            if clean:
                                if len(clean) > 300:
                                    clean = clean[:300] + " ..."
                                log(f"  {clean}", "INFO")
                except Exception as e:
                    log(f"Не удалось записать диагностику старта оркестратора: {e}", "DEBUG")

                return False

        except Exception as e:
            exe_path = self._get_winws_exe()
            summary = publish_startup_diagnosis(diagnose_startup_error(e, exe_path))
            log(summary, "❌ ERROR")
            import traceback

            log(traceback.format_exc(), "DEBUG")
            self.last_error_message = summary
            return False

    def _run_launch_method(self) -> bool:
        if is_orchestra_launch_method(self.launch_method):
            return self._start_orchestra()
        if is_preset_launch_method(self.launch_method):
            return self._start_preset_mode()
        log(f"Неизвестный метод запуска: {self.launch_method}", "❌ ERROR")
        self.last_error_message = f"Неизвестный метод запуска: {self.launch_method}"
        return False

    def _check_installation(self) -> PresetLaunchResult | None:
        """Отказ запуска, если поставке не хватает своих же файлов.

        Одновременно просит слой приложения починить установку: движок чаще
        всего пропадает не сам по себе, а после обновления или карантина
        антивируса, и пользователю нечего чинить руками.
        """
        preflight = check_installation_before_launch(self.launch_method)
        if preflight.ok:
            return None

        log(
            f"Запуск остановлен проверкой целостности ({preflight.cause}): "
            f"{', '.join(preflight.missing) or 'нет данных'}",
            "WARNING",
        )
        try:
            self._runtime_feature.events.publish_installation_damaged(preflight.report)
        except Exception:
            hidden_error()

        log(preflight.message, "❌ ERROR")
        return self._fail(preflight.message)

    def _close_other_bypasses(self) -> None:
        """До первой попытки, а не после неудачи (winws_runtime.runtime.foreign_winws.ForcedClose)."""
        forced = getattr(getattr(self._runtime_feature, "objects", None), "close_foreign", None)
        if forced is None:
            return
        try:
            forced.before_start()
        except Exception as e:
            log(f"Другой обход перед запуском не проверен: {e}", "WARNING")

    def run(self) -> PresetLaunchResult:
        try:
            self._progress("Подготовка к запуску...")

            integrity_failure = self._check_installation()
            if integrity_failure is not None:
                return integrity_failure

            deferred_result = self._resolve_startup_preset_snapshot_if_needed()
            if deferred_result is not None:
                return deferred_result

            is_preset_file, preset_path = self._extract_preset_launch_input()
            skip_stop = False
            previous_process_running = self._has_previous_process()

            if is_preset_file:
                preset_path = self._recover_replaced_preset_path(preset_path)
                ensure_required_files_fast(active_preset_path=preset_path)

            if previous_process_running:
                if not self._validate_preset_before_stop(
                    is_preset_file=is_preset_file,
                    preset_path=preset_path,
                    skip_stop=skip_stop,
                ):
                    return self._result(False, self.last_error_message)
                handed_over = self._hand_over_running_engine(is_preset_file=is_preset_file, preset_path=preset_path)
                if handed_over is not None:
                    return handed_over

            if previous_process_running and self._orchestra_handoff_possible():
                # движок прежней программы (после обновления) работает дальше, пока не запустится новый:
                # новый запускается рядом с ним (--wf-dup-check=0) и потом останавливает его по номеру процесса
                log("Прежний движок работает до запуска нового: обход не прерывается", "INFO")
                skip_stop = True
            self._stop_previous_process_if_needed(
                skip_stop=skip_stop,
                process_running=previous_process_running,
            )

            if starts_forbidden():
                log(PROGRAM_CLOSES, "INFO")
                return self._fail(PROGRAM_CLOSES)
            self._close_other_bypasses()
            self._progress("Запуск DPI...")

            success = self._run_launch_method()
            if success:
                _log_game_protection()
                return self._result(True, "")

            fatal_reason = ""
            mode_param = self.selected_mode
            if isinstance(mode_param, dict) and is_preset_launch_method(self.launch_method):
                if mode_param.get("is_preset_file"):
                    preset_path = str(mode_param.get("preset_path") or "").strip()
                    if not preset_path:
                        fatal_reason = "❌ Ошибка: не указан путь к preset файлу"
                else:
                    fatal_reason = "❌ Для режима профилей нужен preset файл"

            error_msg = fatal_reason or (self.last_error_message or "Не удалось запустить DPI. Проверьте логи")
            self._progress(error_msg)
            return self._result(False, error_msg)

        except Exception as e:
            exe_path = getattr(self.launch_runtime_api, "expected_exe_path", self._get_winws_exe())
            summary = publish_startup_diagnosis(diagnose_startup_error(e, exe_path))
            log(summary, "❌ ERROR")
            return self._result(False, summary)
