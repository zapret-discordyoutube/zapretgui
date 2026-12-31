# winws_runtime/runners/zapret1_runner.py
"""
Strategy runner for Zapret 1 (winws.exe).

Preset changes are applied by the runtime preset coordinator. The runner only
starts, stops, and switches to the concrete preset file it is given.
"""

import os
import hashlib
import shlex
import subprocess
import threading
from typing import Optional
from log.log import log

from settings.mode import ENGINE_WINWS1, EXE_NAME_WINWS1, ZAPRET1_MODE

from .constants import ENGINE_CREATION_FLAGS
from .engine_spawn import run_engine_check, spawn_engine
from .runner_base import StrategyRunnerBase, _PROCESS_STOP_TIMEOUT_SECONDS
from .spawn_failure import is_random_crash, is_silent_exit
from .preset_runner_support import (
    DRY_RUN_TIMEOUT_S,
    PreparedPresetArtifact,
    PresetRunnerState,
    PresetRunnerStateMachine,
    dry_run_timeout_text,
    launch_args_from_preset_text,
    preset_cache_key,
    prune_at_config_cache,
    remember_cache_entry,
)
from winws_runtime.health.engine_crash import report_check_crash
from winws_runtime.health.process_health_check import (
    check_common_crash_causes,
    diagnose_startup_error,
    diagnosis_sentence,
    format_winws_exit_diagnosis,
)
from winws_runtime.health.silent_exit_probe import (
    format_silent_exit_message,
    probe_silent_exit,
)
from winws_runtime.health.winws_output import relevant_error_line
from winws_runtime.engine.process_control import stop_process
from winws_runtime.runtime.system_ops import stop_previous_engines_runtime
from winws_runtime.engine.startup import (
    DEFAULT_SETTLE_SECONDS,
    REASON_ALIVE_WITHOUT_MARKER,
    wait_engine_ready,
)
from utils.atomic_text import read_preset_file_text
from utils.hidden_errors import hidden_error


class Winws1StrategyRunner(StrategyRunnerBase):
    """
    Runner for Zapret 1 (winws.exe).
    Simple version without Lua functionality.
    """

    def __init__(self, winws_exe_path: str):
        """
        Args:
            winws_exe_path: Path to winws.exe
        """
        super().__init__(winws_exe_path)
        # Human-readable last start error (for UI/status).
        self.last_error: Optional[str] = None
        self._preset_file_path: Optional[str] = None
        self._prepared_preset_cache: dict[tuple[str, int, int], PreparedPresetArtifact] = {}
        # Snapshot state и долгий lifecycle не должны конкурировать за один lock.
        self._state_lock = threading.RLock()
        self._operation_lock = threading.RLock()
        self._runner_state = PresetRunnerStateMachine()
        self._last_spawn_exit_code: Optional[int] = None
        self._last_spawn_stderr: str = ""

    def _set_last_error(self, message: Optional[str], *, notify: bool = True) -> None:
        try:
            text = str(message or "").strip()
        except Exception:
            hidden_error()
            text = ""
        self.last_error = text or None
        if text and notify:
            self.notify_launch_error(text)

    def get_runner_state_snapshot(self):
        with self._state_lock:
            return self._runner_state.snapshot()

    def _operation_guard(self):
        """Сериализует start/stop/switch, оставляя snapshot доступным сразу."""
        lock = getattr(self, "_operation_lock", None)
        if lock is None:
            # Поддерживает узкие object.__new__-стабы в тестах.
            lock = threading.RLock()
            self._operation_lock = lock
        return lock

    def _set_runner_state_locked(
        self,
        state: PresetRunnerState,
        *,
        preset_path: str = "",
        strategy_name: str = "",
        pid: int | None = None,
        error: str = "",
        reason: str = "",
        allow_same: bool = False,
        publish_failure: bool = True,
    ):
        with self._state_lock:
            snapshot = self._runner_state.transition(
                state,
                preset_path=preset_path,
                strategy_name=strategy_name,
                pid=pid,
                error=error,
                reason=reason,
                allow_same=allow_same,
            )
        log(
            f"Runner state: {snapshot.state.value} "
            f"(gen={snapshot.generation}, reason={snapshot.reason}, preset={snapshot.preset_path})",
            "DEBUG",
        )
        if state == PresetRunnerState.FAILED and publish_failure:
            self.publish_runner_failure(
                launch_method=ZAPRET1_MODE,
                error=error,
            )
        return snapshot

    def _compile_preset_artifact(self, preset_path: str) -> PreparedPresetArtifact:
        p = str(preset_path or "").strip()
        if not p:
            return PreparedPresetArtifact("", None, "", tuple(), False, "Не указан путь к preset файлу")
        if not os.path.exists(p):
            return PreparedPresetArtifact(p, None, "", tuple(), False, f"Preset файл не найден: {p}")

        for _attempt in range(2):
            cache_key = preset_cache_key(p)
            if cache_key is not None:
                with self._state_lock:
                    cached = self._prepared_preset_cache.get(cache_key)
                if cached is not None and self._launch_args_files_exist(cached.launch_args):
                    return cached

            try:
                source_text = read_preset_file_text(p)
            except Exception as e:
                return PreparedPresetArtifact(p, None, "", tuple(), False, f"Не удалось прочитать preset файл: {e}")

            try:
                at_config_path = self._write_winws1_at_config(p, source_text)
            except Exception as e:
                return PreparedPresetArtifact(
                    preset_path=p,
                    cache_key=cache_key,
                    normalized_text="",
                    launch_args=tuple(),
                    validation_ok=False,
                    validation_report=f"Не удалось подготовить preset файл: {e}",
                )

            artifact = PreparedPresetArtifact(
                preset_path=p,
                cache_key=cache_key,
                normalized_text=source_text,
                launch_args=(f"@{at_config_path}",),
                validation_ok=True,
                validation_report="",
            )

            final_cache_key = preset_cache_key(p)
            if cache_key is not None and final_cache_key == cache_key:
                with self._state_lock:
                    remember_cache_entry(self._prepared_preset_cache, cache_key, artifact)
                return artifact

        return artifact

    def stop_background_watchers(self) -> None:
        return None

    def _stop_process_only_locked(self) -> None:
        """Stops only the current winws.exe process; the driver stays loaded."""
        try:
            process = self.running_process
            if not (process and self.is_running()):
                return

            pid = process.pid
            strategy_name = self.current_launch_label or "unknown"
            self._set_runner_state_locked(
                PresetRunnerState.STOPPING,
                preset_path=str(self._preset_file_path or ""),
                strategy_name=str(strategy_name),
                pid=pid,
                reason="stop_process_only",
            )
            log(f"Fast switch: stopping '{strategy_name}' (PID: {pid})", "INFO")

            if stop_process(process, timeout=_PROCESS_STOP_TIMEOUT_SECONDS):
                log(f"Fast switch: process stopped, exit confirmed (PID: {pid})", "SUCCESS")
            else:
                log(
                    f"Процесс winws не завершился за {_PROCESS_STOP_TIMEOUT_SECONDS:g} с (PID: {pid})",
                    "ERROR",
                )

            self.running_process = None
            self._set_runner_state_locked(
                PresetRunnerState.IDLE,
                preset_path=str(self._preset_file_path or ""),
                strategy_name=str(strategy_name),
                reason="stop_completed",
            )
        except Exception as e:
            log(f"Fast switch: error stopping process: {e}", "ERROR")

    def _clear_process_state_locked(self) -> None:
        self.running_process = None
        self.current_launch_label = None
        self.current_strategy_args = None

    def _winws1_startup_output_dir(self) -> str:
        return os.path.join(str(self.work_dir or ""), "user", "tmp", "winws1_startup_output")

    def _startup_output_path_for_artifact(self, artifact: PreparedPresetArtifact) -> str:
        digest_source = (
            f"{os.path.abspath(str(artifact.preset_path or ''))}\0"
            f"{' '.join(str(arg or '') for arg in artifact.launch_args)}"
        ).encode("utf-8", "surrogatepass")
        digest = hashlib.sha1(digest_source).hexdigest()[:20]
        return os.path.join(self._winws1_startup_output_dir(), f"winws1_startup_{digest}.log")

    def _refresh_artifact_if_source_changed_locked(
        self,
        artifact: PreparedPresetArtifact,
    ) -> PreparedPresetArtifact:
        artifact_key = getattr(artifact, "cache_key", None)
        if artifact_key is None:
            return artifact

        current_key = preset_cache_key(artifact.preset_path)
        if current_key == artifact_key:
            return artifact

        log(
            f"Preset changed before winws spawn, rebuilding launch args: {artifact.preset_path}",
            "INFO",
        )
        return self._compile_preset_artifact(artifact.preset_path)

    def _build_winws1_at_config_text(self, source_text: str) -> str:
        args = self._resolve_file_paths(launch_args_from_preset_text(source_text))
        if not args:
            return ""
        return "\n".join(shlex.quote(arg) for arg in args) + "\n"

    def _winws1_at_config_dir(self) -> str:
        return os.path.join(str(self.work_dir or ""), "user", "tmp", "winws1_at_config")

    def _write_winws1_at_config(self, preset_path: str, source_text: str) -> str:
        config_text = self._build_winws1_at_config_text(source_text)
        digest_source = f"{os.path.abspath(str(preset_path or ''))}\0{config_text}".encode("utf-8", "surrogatepass")
        digest = hashlib.sha1(digest_source).hexdigest()[:20]
        config_dir = self._winws1_at_config_dir()
        os.makedirs(config_dir, exist_ok=True)
        config_path = os.path.join(config_dir, f"winws1_at_{digest}.txt")

        try:
            with open(config_path, "r", encoding="utf-8", errors="replace") as f:
                if f.read() == config_text:
                    prune_at_config_cache(config_dir, config_path, filename_prefix="winws1_")
                    return config_path
        except FileNotFoundError:
            pass
        except Exception:
            hidden_error()

        with open(config_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(config_text)
        prune_at_config_cache(config_dir, config_path, filename_prefix="winws1_")
        return config_path

    def _write_winws1_dry_run_at_config(self, artifact: PreparedPresetArtifact) -> str:
        launch_arg = str((artifact.launch_args or ("",))[0] or "")
        if not launch_arg.startswith("@") or len(launch_arg) <= 1:
            raise ValueError("Zapret 1 dry-run requires an @config launch artifact")

        source_config_path = launch_arg[1:]
        with open(source_config_path, "r", encoding="utf-8", errors="replace") as f:
            config_text = f.read()
        if "--dry-run" not in {line.strip() for line in config_text.splitlines()}:
            config_text = config_text.rstrip("\r\n") + "\n--dry-run\n"

        digest_source = f"{os.path.abspath(source_config_path)}\0{config_text}".encode(
            "utf-8",
            "surrogatepass",
        )
        digest = hashlib.sha1(digest_source).hexdigest()[:20]
        config_dir = self._winws1_at_config_dir()
        os.makedirs(config_dir, exist_ok=True)
        config_path = os.path.join(config_dir, f"winws1_dry_run_{digest}.txt")

        try:
            with open(config_path, "r", encoding="utf-8", errors="replace") as f:
                if f.read() == config_text:
                    prune_at_config_cache(config_dir, config_path, filename_prefix="winws1_")
                    return config_path
        except FileNotFoundError:
            pass
        except Exception:
            hidden_error()

        with open(config_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(config_text)
        prune_at_config_cache(config_dir, config_path, filename_prefix="winws1_")
        return config_path

    def _run_preset_dry_run_locked(
        self,
        artifact: PreparedPresetArtifact,
        *,
        notify_failure: bool = True,
    ) -> bool:
        missing_dlls = self._get_missing_windows_system_dependencies()
        if missing_dlls:
            message = self._format_missing_windows_system_dependency_error(missing_dlls)
            self._last_spawn_exit_code = -1
            self._last_spawn_stderr = message
            self._set_last_error(message, notify=False)
            log(message, "WARNING")
            return False

        try:
            dry_run_config_path = self._write_winws1_dry_run_at_config(artifact)
            for attempt in (1, 2):
                completed = run_engine_check(
                    [self.winws_exe, f"@{dry_run_config_path}"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    startupinfo=self._create_startup_info(),
                    creationflags=ENGINE_CREATION_FLAGS,
                    cwd=self.work_dir,
                    timeout=DRY_RUN_TIMEOUT_S,
                )
                if attempt == 1 and is_random_crash(completed.returncode):
                    log(f"{ENGINE_WINWS1} упал на проверке пресета (0x{completed.returncode & 0xFFFFFFFF:08X}) — проверяем ещё раз",
                        "WARNING")
                    continue
                break
        except subprocess.TimeoutExpired:
            log(dry_run_timeout_text(ENGINE_WINWS1), "WARNING")
            return True
        except Exception as e:
            message = f"Не удалось проверить preset перед запуском: {e}"
            self._last_spawn_exit_code = -1
            self._last_spawn_stderr = message
            log(message, "INFO")
            diagnosis = diagnose_startup_error(e, self.winws_exe, only_checking=True)
            log(diagnosis, "INFO")  # ошибку с этой же причиной говорит конец всей операции
            self._set_last_error(f"{EXE_NAME_WINWS1} не запустился. {diagnosis_sentence(diagnosis)}", notify=False)
            return False

        output = self._decode_dry_run_output(completed.stdout, completed.stderr)
        self._last_spawn_exit_code = int(completed.returncode)
        self._last_spawn_stderr = output
        if completed.returncode == 0:
            return True

        # без строки с ошибкой показывается последняя: winws1 печатает ход загрузки списков, и место, где он
        # остановился, — в конце. Автоотчёты 2026-12-21: у ~40 человек «причиной» стояла первая строка
        # «Loading hostlist …\russia-blacklist.txt», а сам вывод в журнал попадал только первыми 500 знаками
        summary = relevant_error_line(output, fallback="last")
        if not summary and is_silent_exit(completed.returncode, output):
            message = self._build_silent_exit_message(completed.returncode)
        else:
            detail = f": {summary[:200]}" if summary else ""
            message = f"Проверка preset для winws не прошла (код {completed.returncode}){detail}"
        self._set_last_error(message, notify=False)
        if output:
            log(f"Winws1 dry-run error (код {completed.returncode}), конец вывода: {output[-1500:]}", "WARNING")
        else:
            log(message, "WARNING")
        if not report_check_crash(EXE_NAME_WINWS1, int(completed.returncode)):
            self._report_dry_run_failure(int(completed.returncode), output)
        return False

    @staticmethod
    def _report_dry_run_failure(code: int, output: str) -> None:
        """Отказ движка в проверке пресета — в автоотчёт со снимком журнала (конец вывода winws в сводке)."""
        try:
            from reports.public import request_log_upload

            tail = [line.strip() for line in str(output or "").splitlines() if line.strip()][-8:]
            request_log_upload("engine", {"preset_check": "winws1", "exit_code": code, "tail": tail})
        except Exception:
            hidden_error()

    @staticmethod
    def _decode_dry_run_output(stdout_data, stderr_data) -> str:
        data = b""
        for chunk in (stdout_data, stderr_data):
            if isinstance(chunk, bytes):
                data += chunk
            elif chunk:
                data += str(chunk).encode("utf-8", errors="replace")
        return data.decode("utf-8", errors="replace").strip()

    @staticmethod
    def _launch_args_files_exist(launch_args: tuple[str, ...]) -> bool:
        if not launch_args:
            return False
        for arg in launch_args:
            value = str(arg or "")
            if value.startswith("@") and len(value) > 1 and not os.path.exists(value[1:]):
                return False
        return True

    def _spawn_process_locked(
        self,
        artifact: PreparedPresetArtifact,
        strategy_name: str,
        *,
        notify_failure: bool = True,
        stable_start_window_seconds: float = 1.0,
    ) -> bool:
        """One quiet spawn attempt (see Winws2StrategyRunner._spawn_process_locked).

        Failure details go to `_last_spawn_exit_code` / `_last_spawn_stderr` and
        `last_error`; user-facing publication happens once at the operation level.
        `notify_failure` is kept for signature compatibility only.
        """
        if not artifact.launch_args:
            self._set_last_error(
                "Не удалось подготовить аргументы запуска из preset файла",
                notify=False,
            )
            return False

        try:
            cmd = [self.winws_exe, *artifact.launch_args]

            # Вывод winws идёт в файл: по нему подтверждается готовность и
            # разбирается причина отказа. Раньше он выбрасывался целиком, и
            # диагностика по тексту ошибки для winws не работала.
            startup_output_path = self._startup_output_path_for_artifact(artifact)
            self._last_startup_output_path = startup_output_path
            startup_output_file = None
            startup_stdout = subprocess.DEVNULL
            startup_stderr = subprocess.DEVNULL
            try:
                os.makedirs(os.path.dirname(startup_output_path), exist_ok=True)
                startup_output_file = open(startup_output_path, "wb")
                startup_stdout = startup_output_file
                startup_stderr = startup_output_file
            except Exception as exc:
                log(f"Не удалось открыть файл стартового вывода winws: {exc}", "DEBUG")

            self._set_runner_state_locked(
                PresetRunnerState.STARTING,
                preset_path=artifact.preset_path,
                strategy_name=strategy_name,
                reason="start_from_preset",
            )
            try:
                self.running_process = spawn_engine(
                    cmd,
                    stdout=startup_stdout,
                    stderr=startup_stderr,
                    stdin=subprocess.DEVNULL,
                    startupinfo=self._create_startup_info(),
                    creationflags=ENGINE_CREATION_FLAGS,
                    cwd=self.work_dir
                )
            finally:
                if startup_output_file is not None:
                    try:
                        startup_output_file.close()
                    except Exception:
                        hidden_error()

            self.current_launch_label = strategy_name
            self.current_strategy_args = list(artifact.launch_args)
            self._last_spawn_exit_code = None
            self._last_spawn_stderr = ""

            # Подтверждение запуска — строка готовности из вывода самого winws.
            start_outcome = wait_engine_ready(
                self.running_process,
                startup_output_path if startup_output_file is not None else "",
                settle=min(float(stable_start_window_seconds), DEFAULT_SETTLE_SECONDS),
                alive_window=stable_start_window_seconds,
            )
            if start_outcome.started:
                if start_outcome.reason == REASON_ALIVE_WITHOUT_MARKER:
                    log(
                        f"{EXE_NAME_WINWS1} жив, но не сообщил о готовности за "
                        f"{start_outcome.elapsed:.1f} с; считаем запуск состоявшимся",
                        "WARNING",
                    )
                self._set_runner_state_locked(
                    PresetRunnerState.RUNNING,
                    preset_path=artifact.preset_path,
                    strategy_name=strategy_name,
                    pid=self.running_process.pid,
                    reason="start_confirmed",
                )
                log(
                    f"Strategy '{strategy_name}' started from preset (PID: {self.running_process.pid})",
                    "SUCCESS",
                )
                self._set_last_error(None)
                self._start_process_exit_watcher(self.running_process)
                return True

            exit_code = self.running_process.poll()
            if exit_code is None:
                # Сюда попадает только завершившийся процесс; если он всё же
                # жив, его нельзя терять — останавливаем с подтверждением.
                stop_process(self.running_process, timeout=_PROCESS_STOP_TIMEOUT_SECONDS)
                exit_code = self.running_process.poll()
            if exit_code is None:
                exit_code = -1
            # A single failed attempt is not yet a failed operation: retries may
            # follow, so log at INFO and defer user-facing publication to
            # _publish_final_launch_failure at the end of the whole operation.
            stderr_output = self._read_startup_output_file(startup_output_path)
            if stderr_output:
                log(f"Error: {stderr_output[:500]}", "INFO")

            self._last_spawn_exit_code = int(exit_code)
            self._last_spawn_stderr = str(stderr_output or "")
            log(f"Strategy '{strategy_name}' exited immediately (code: {exit_code})", "INFO")
            self._set_runner_state_locked(
                PresetRunnerState.FAILED,
                preset_path=artifact.preset_path,
                strategy_name=strategy_name,
                error=str(stderr_output or ""),
                reason="process_exited_during_start",
                publish_failure=False,
            )

            from winws_runtime.health.process_health_check import diagnose_winws_exit

            diag = diagnose_winws_exit(exit_code, stderr_output)
            if diag:
                self._set_last_error(
                    format_winws_exit_diagnosis(diag, exe_name=EXE_NAME_WINWS1),
                    notify=False,
                )
                log(f"Diagnosis: {diag.cause} | Fix: {diag.solution} | auto_fix={diag.auto_fix}", "INFO")
                self._log_driver_facts(stderr_output)
            else:
                from winws_runtime.health.post_mortem import closed_at_start_message

                summary = relevant_error_line(stderr_output, fallback="first")
                closed = closed_at_start_message(exit_code, stderr_output)
                if closed:
                    self._set_last_error(f"winws: {closed}", notify=False)
                elif summary:
                    self._set_last_error(
                        f"winws завершился сразу (код {exit_code}): {summary[:200]}",
                        notify=False,
                    )
                elif is_silent_exit(exit_code, stderr_output):
                    self._set_last_error(self._build_silent_exit_message(exit_code), notify=False)
                else:
                    self._set_last_error(f"winws завершился сразу (код {exit_code})", notify=False)

            self._clear_process_state_locked()
            return False
        except Exception as e:
            diagnosis = diagnose_startup_error(e, self.winws_exe)
            log(diagnosis, "INFO")  # одной строкой: ошибку с этой же причиной говорит конец всей операции
            try:
                self._set_last_error(diagnosis_sentence(diagnosis), notify=False)
            except Exception:
                hidden_error()
                self._set_last_error(None, notify=False)
            self._set_runner_state_locked(
                PresetRunnerState.FAILED,
                preset_path=artifact.preset_path,
                strategy_name=strategy_name,
                error=diagnosis_sentence(diagnosis),
                reason="spawn_exception",
                publish_failure=False,
            )
            import traceback
            log(traceback.format_exc(), "DEBUG")
            self._clear_process_state_locked()
            return False

    def switch_preset_file_fast(self, preset_path: str, strategy_name: str = "Preset", *, is_current=None) -> bool:
        """Fast path for switching running preset mode without full start pipeline."""
        if not os.path.exists(preset_path):
            log(f"Fast switch preset file not found: {preset_path}", "ERROR")
            self._set_last_error(f"Preset файл не найден: {preset_path}", notify=False)
            return False

        self._set_last_error(None)

        with self._operation_guard():
            artifact = self._compile_preset_artifact(preset_path)
            if not artifact.validation_ok:
                self._set_runner_state_locked(
                    PresetRunnerState.FAILED,
                    preset_path=preset_path,
                    strategy_name=strategy_name,
                    error=artifact.validation_report,
                    reason="manual_switch_compile_failed",
                    publish_failure=False,
                )
                self._set_last_error(artifact.validation_report, notify=False)
                return False

            if callable(is_current) and not bool(is_current()):
                log("Fast preset switch skipped before stop: request is stale", "DEBUG")
                return True

            if self.running_process and self.is_running():
                from winws_runtime.health.game_protection import refusing_protection

                protection = refusing_protection()
                if protection:
                    # второй winws рядом с первым не работает, а после остановки фильтры не откроются до конца игры
                    log(f"Смена пресета отложена: работает защита {protection}, прежний winws не останавливаем", "WARNING")
                    self._set_last_error(
                        f"Работает защита {protection}: Windows не примет новые фильтры (0x8032000A)", notify=False
                    )
                    return False
                self._stop_process_only_locked()

            artifact = self._refresh_artifact_if_source_changed_locked(artifact)
            if not artifact.validation_ok:
                self._set_runner_state_locked(
                    PresetRunnerState.FAILED,
                    preset_path=preset_path,
                    strategy_name=strategy_name,
                    error=artifact.validation_report,
                    reason="manual_switch_recompile_failed",
                    publish_failure=False,
                )
                self._set_last_error(artifact.validation_report, notify=False)
                return False

            if callable(is_current) and not bool(is_current()):
                log("Fast preset switch skipped before spawn: request is stale", "DEBUG")
                return True

            self._preset_file_path = preset_path
            success = self._spawn_process_locked(artifact, strategy_name, notify_failure=False)
            if not success:
                success = self._retry_fast_switch_after_failed_spawn_locked(
                    artifact,
                    strategy_name,
                )
        return success

    def _cleanup_before_fast_switch_retry_locked(self) -> None:
        """Hook: winws1 исторически чистит через _prepare_cleanup_before_spawn_locked."""
        self._prepare_cleanup_before_spawn_locked(retry_count=1)

    def _spawn_fast_switch_retry_locked(self, artifact: PreparedPresetArtifact, strategy_name: str) -> bool:
        """Hook общего fast-switch retry: обычный spawn winws."""
        return bool(self._spawn_process_locked(artifact, strategy_name, notify_failure=False))

    def start_from_preset_file(
        self,
        preset_path: str,
        strategy_name: str = "Preset",
        _retry_count: int = 0,
        _stable_start_window_seconds: float = 1.0,
    ) -> bool:
        """
        Запускает движок Zapret 1 из выбранного preset-файла.

        Это основной путь для обычного запуска zapret1_mode.
        """
        max_retries = 2

        if not os.path.exists(preset_path):
            log(f"Preset file not found: {preset_path}", "WARNING")
            self._set_last_error(f"Preset файл не найден: {preset_path}", notify=False)
            self._publish_final_launch_failure(
                launch_method=ZAPRET1_MODE,
                fallback_message=f"{EXE_NAME_WINWS1} не запустился",
            )
            return False

        self._set_last_error(None)

        with self._operation_guard():
            success = self._start_from_preset_file_locked(
                preset_path,
                strategy_name,
                retry_count=int(_retry_count),
                max_retries=int(max_retries),
                stable_start_window_seconds=float(_stable_start_window_seconds),
            )

        if not success:
            # Single user-facing publication for the whole operation,
            # after every retry inside the locked flow has been exhausted.
            self._publish_final_launch_failure(
                launch_method=ZAPRET1_MODE,
                fallback_message=f"{EXE_NAME_WINWS1} не запустился",
            )
        return success

    def _stop_own_engine_processes(self) -> bool:
        """Свои winws, включая движок, который обновление по файлам отодвинуло в ``.update``.

        Zapret 1 не работает рядом с копией с тем же фильтром: winws держит mutex
        ``Global\\winws_arg_<хэш фильтра>``, и его проверяет даже ``--dry-run``. Zapret 2
        принимает отодвинутый движок и гасит его после старта нового; Zapret 1 так не умеет,
        поэтому прежний движок останавливается до запуска (автоотчёты 2026-12-21: после
        обновления запуск Zapret 1 падал на «A copy of winws is already running with the
        same filter», у 17 установок за полдня).
        """
        return stop_previous_engines_runtime(0, timeout=_PROCESS_STOP_TIMEOUT_SECONDS)

    def _prepare_cleanup_before_spawn_locked(self, *, retry_count: int) -> None:
        if retry_count > 0:
            # Повтор после сбоя запуска: свои winws остановлены, драйвер свободен.
            self._recover_windivert()
        else:
            self._stop_own_engine_processes()

    def _relaunch_after_failed_spawn_locked(
        self,
        preset_path: str,
        strategy_name: str,
        *,
        retry_count: int,
        stable_start_window_seconds: float,
        max_retries: int,
    ) -> bool:
        """Hook общей retry-оркестрации: повторный запуск winws1."""
        return self._start_from_preset_file_locked(
            preset_path,
            strategy_name,
            retry_count=retry_count + 1,
            max_retries=max_retries,
            stable_start_window_seconds=stable_start_window_seconds,
        )

    def _retry_hook_after_transient_locked(
        self,
        preset_path: str,
        strategy_name: str,
        *,
        exit_code: int,
        stderr_output: str,
        retry_count: int,
        stable_start_window_seconds: float,
        max_retries: int,
    ):
        """Hook: winws1 повторяет неклассифицированный код 1 без вывода один раз."""
        if self._should_retry_unclassified_code_one(exit_code, stderr_output, retry_count=retry_count):
            log(
                "Winws1 exited with code 1 without diagnostic output after dry-run passed; retrying once",
                "WARNING",
            )
            return self._relaunch_after_failed_spawn_locked(
                preset_path,
                strategy_name,
                retry_count=retry_count,
                stable_start_window_seconds=stable_start_window_seconds,
                max_retries=max_retries,
            )
        return None

    def _retry_hook_conflict_and_tail_locked(
        self,
        preset_path: str,
        strategy_name: str,
        *,
        exit_code: int,
        stderr_output: str,
        retry_count: int,
        stable_start_window_seconds: float,
        max_retries: int,
    ) -> bool:
        """Hook: conflict-ретрай winws1 ограничен max_retries; в конце — подсказки."""
        if self._is_windivert_conflict_error(stderr_output, exit_code) and retry_count < max_retries:
            log(f"Detected WinDivert conflict, automatic retry ({retry_count + 1}/{max_retries})...", "INFO")
            return self._relaunch_after_failed_spawn_locked(
                preset_path,
                strategy_name,
                retry_count=retry_count,
                stable_start_window_seconds=stable_start_window_seconds,
                max_retries=max_retries,
            )

        causes = check_common_crash_causes()
        if causes:
            log("Possible causes:", "INFO")
            for line in causes.split('\n')[:5]:
                log(f"  {line}", "INFO")

        return False

    def _build_silent_exit_message(self, exit_code) -> str:
        """Диагноз молчаливого отказа winws1: только проверяемые факты."""
        report = probe_silent_exit(exe_path=str(self.winws_exe or ""), process_name=EXE_NAME_WINWS1)
        log(f"Silent exit probe: {report.log_summary()}", "INFO")
        return format_silent_exit_message(report, exe_name=EXE_NAME_WINWS1, exit_code=exit_code)

    @staticmethod
    def _should_retry_unclassified_code_one(exit_code: int, stderr_output: str, *, retry_count: int) -> bool:
        if retry_count >= 1:
            return False
        return is_silent_exit(exit_code, stderr_output)

    def _start_from_preset_file_locked(
        self,
        preset_path: str,
        strategy_name: str,
        *,
        retry_count: int,
        max_retries: int,
        stable_start_window_seconds: float = 1.0,
    ) -> bool:
        artifact = self._compile_preset_artifact(preset_path)
        if not artifact.validation_ok:
            self._set_runner_state_locked(
                PresetRunnerState.FAILED,
                preset_path=preset_path,
                strategy_name=strategy_name,
                error=artifact.validation_report,
                reason="launch_compile_failed",
                publish_failure=False,
            )
            self._set_last_error(artifact.validation_report, notify=False)
            return False

        if self.running_process and self.is_running():
            log("Stopping previous process before starting new one", "INFO")
            self._stop_process_only_locked()

        self._prepare_cleanup_before_spawn_locked(retry_count=retry_count)
        if not self._ensure_windivert_ready_before_spawn():
            return self._fail_spawn_for_windivert_readiness(context="spawn")

        if not os.path.exists(self.winws_exe):
            log(f"{EXE_NAME_WINWS1} disappeared: {self.winws_exe}", "WARNING")
            self._set_last_error(f"{EXE_NAME_WINWS1} не найден: {self.winws_exe}", notify=False)
            return False

        if not self._run_preset_dry_run_locked(artifact):
            return False

        self._preset_file_path = preset_path
        success = self._spawn_process_locked(
            artifact,
            strategy_name,
            stable_start_window_seconds=stable_start_window_seconds,
        )
        if success:
            return True

        return self._maybe_retry_after_failed_spawn_locked(
            preset_path,
            strategy_name,
            retry_count=retry_count,
            max_retries=max_retries,
            stable_start_window_seconds=stable_start_window_seconds,
        )

    def stop(self, *, cleanup_services: bool = True) -> bool:
        """Stops the running winws.exe process."""
        with self._operation_guard():
            if self.running_process and self.is_running():
                self._set_runner_state_locked(
                    PresetRunnerState.STOPPING,
                    preset_path=str(self._preset_file_path or ""),
                    strategy_name=str(self.current_launch_label or ""),
                    pid=self.running_process.pid,
                    reason="public_stop",
                )
            self._preset_file_path = None
            success = super().stop(cleanup_services=cleanup_services)
            self._set_runner_state_locked(
                PresetRunnerState.IDLE,
                reason="public_stop_completed",
                allow_same=True,
            )
            return success
