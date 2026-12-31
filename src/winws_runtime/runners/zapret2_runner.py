# winws_runtime/runners/zapret2_runner.py
"""
Strategy runner for Zapret 2 (winws2.exe).

Preset changes are applied by the runtime preset coordinator. The runner only
starts, stops, and switches to the concrete preset file it is given.
"""

import hashlib
import os
import re
import shlex
import subprocess
import time
import threading
from collections.abc import Callable
from typing import Optional, TypeVar

from log.log import log
from settings.mode import ENGINE_WINWS2, EXE_NAME_WINWS2, ZAPRET2_MODE

from .runner_base import StrategyRunnerBase, _PROCESS_STOP_TIMEOUT_SECONDS
from .spawn_failure import (
    STATUS_DLL_INIT_FAILED,
    classify_spawn_failure,
    is_leaving_driver,
    is_random_crash,
    is_silent_exit,
)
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
from .constants import ENGINE_CREATION_FLAGS
from .engine_spawn import run_engine_check, spawn_engine
from winws_runtime.health.engine_crash import report_check_crash
from winws_runtime.health.process_health_check import (
    diagnose_startup_error,
    diagnosis_sentence,
    diagnose_winws_exit,
    format_winws_exit_diagnosis,
)
from winws_runtime.health.silent_exit_probe import (
    format_silent_exit_message,
    probe_silent_exit,
)
from winws_runtime.health.winws_output import explain_list_registration_failure, relevant_error_line
from winws_runtime.engine.driver import wait_leaving_drivers
from winws_runtime.engine.process_control import adopt_engine_process, stop_process
from winws_runtime.engine.startup import (
    DEFAULT_SETTLE_SECONDS,
    REASON_ALIVE_WITHOUT_MARKER,
    wait_engine_ready,
)
from winws_runtime.runtime.system_ops import has_own_winws_process
from utils.atomic_text import read_preset_file_text
from utils.hidden_errors import hidden_error


_WINDOWS_ABS_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")
_STATUS_DLL_INIT_FAILED = STATUS_DLL_INIT_FAILED
# Сколько раз повторять запуск winws2 при сбое инициализации процесса
# (0xC0000142). Замер на живой Windows: сбой случается примерно раз на 200
# запусков, от паузы перед запуском не зависит (с паузой 0,15 с — та же
# частота), а немедленный повтор проходит. Поэтому повтор без пауз.
_TRANSIENT_DRY_RUN_RETRIES = 2
# Сколько символов стартового вывода winws2 попадает в общий лог при отказе.
_STARTUP_OUTPUT_LOG_LIMIT = 2000
_DIRECT_NETWORK_RESTORE_STABLE_WINDOW_SEC = 0.3
_DirectResult = TypeVar("_DirectResult")


def _is_windows_abs(path: str) -> bool:
    try:
        return bool(_WINDOWS_ABS_RE.match(str(path or "")))
    except Exception:
        hidden_error()
        return False


def _strip_outer_quotes(value: str) -> str:
    v = str(value or "").strip()
    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
        v = v[1:-1]
    return v.strip()


class Winws2StrategyRunner(StrategyRunnerBase):
    """
    Runner for Zapret 2 (winws2.exe).

    Features:
    - Full Lua support
    - Uses winws2.exe executable
    """

    def __init__(self, winws_exe_path: str):
        """
        Initialize winws2 strategy runner.

        Args:
            winws_exe_path: Path to winws2.exe
        """
        super().__init__(winws_exe_path)
        self._preset_file_path: Optional[str] = None
        # Human-readable last start error (for UI/status).
        self.last_error: Optional[str] = None
        self._prepared_preset_cache: dict[tuple[str, int, int], PreparedPresetArtifact] = {}
        # Состояние и долгие операции защищаются разными блокировками.
        # UI/monitor могут мгновенно прочитать immutable snapshot даже тогда,
        # когда worker несколько секунд запускает или останавливает winws2.
        self._state_lock = threading.RLock()
        self._operation_lock = threading.RLock()
        self._runner_state = PresetRunnerStateMachine()
        self._last_spawn_exit_code: Optional[int] = None
        self._last_spawn_stderr: str = ""
        # The spawned winws2 keeps writing stdout/stderr to this file for its
        # whole life; post-mortem diagnosis reads it after an unexpected death.
        self._last_startup_output_path: str = ""
        # Имя @config содержит sha1 содержимого: совпадение launch_args с
        # применёнными означает идентичную конфигурацию работающего процесса.
        self._last_applied_base_launch_args: tuple[str, ...] = ()

        log("Winws2StrategyRunner initialized", "INFO")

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
        """Сериализует lifecycle-операции, не закрывая чтение state snapshot."""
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
                launch_method=ZAPRET2_MODE,
                error=error,
            )
        return snapshot

    def validate_preset_file(self, preset_path: str) -> tuple[bool, str]:
        artifact = self._compile_preset_artifact(preset_path)
        return artifact.validation_ok, artifact.validation_report

    def _collect_missing_preset_references_from_text(self, content: str) -> list[tuple[str, str]]:
        """Returns list of (ref, expected_abs_path) for missing referenced files."""

        def _norm_slashes(s: str) -> str:
            return str(s or "").replace("\\", "/")

        def _resolve_candidates(raw_value: str) -> list[str]:
            v = str(raw_value or "").strip()
            if not v:
                return []

            # Some options allow @file values.
            if v.startswith("@"):
                v = v[1:].strip()

            v = _strip_outer_quotes(v)
            if not v:
                return []

            # Windows absolute should be detected even in non-Windows dev.
            if os.path.isabs(v) or _is_windows_abs(v):
                return [os.path.normpath(v)]

            # Relative with folders.
            if "/" in v or "\\" in v:
                return [os.path.normpath(os.path.join(self.work_dir, v))]

            # Bare filename: winws2 opens it relative to work_dir, like any
            # other relative path (no per-option default folder).
            return [os.path.normpath(os.path.join(self.work_dir, v))]

        def _exists_any(paths: list[str]) -> bool:
            for p in paths:
                try:
                    if p and os.path.exists(p):
                        return True
                except Exception:
                    hidden_error()
                    continue
            return False

        missing: list[tuple[str, str]] = []
        seen: set[str] = set()

        try:
            for raw in str(content or "").splitlines():
                line = (raw or "").strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    continue

                key, _sep, value = line.partition("=")
                key_l = key.strip().lower()
                value_s = value.strip()

                # lists/*.txt
                if key_l in ("--hostlist", "--ipset", "--hostlist-exclude", "--ipset-exclude"):
                    candidates = _resolve_candidates(value_s)
                    if candidates and (not _exists_any(candidates)):
                        ref = f"{key.strip()}={_norm_slashes(_strip_outer_quotes(value_s).lstrip('@'))}"
                        expected = candidates[0] if candidates else ""
                        k = ref.lower()
                        if k not in seen:
                            seen.add(k)
                            missing.append((ref, expected))
                    continue

                # lua/*.lua
                if key_l == "--lua-init":
                    # nfqws2 принимает здесь не только @файл, но и исходный
                    # Lua-код. Встроенный код не является файловой ссылкой и
                    # не должен попадать в проверку существования ресурсов.
                    unquoted_value = _strip_outer_quotes(value_s)
                    looks_like_lua_source = (
                        not unquoted_value.startswith("@")
                        and not unquoted_value.lower().endswith(".lua")
                    )
                    if looks_like_lua_source:
                        continue
                    candidates = _resolve_candidates(value_s)
                    if candidates and (not _exists_any(candidates)):
                        ref = f"{key.strip()}={_norm_slashes(_strip_outer_quotes(value_s).lstrip('@'))}"
                        expected = candidates[0] if candidates else ""
                        k = ref.lower()
                        if k not in seen:
                            seen.add(k)
                            missing.append((ref, expected))
                    continue

                # windivert.filter/*
                if key_l == "--wf-raw-part":
                    candidates = _resolve_candidates(value_s)
                    if candidates and (not _exists_any(candidates)):
                        ref = f"{key.strip()}={_norm_slashes(_strip_outer_quotes(value_s).lstrip('@'))}"
                        expected = candidates[0] if candidates else ""
                        k = ref.lower()
                        if k not in seen:
                            seen.add(k)
                            missing.append((ref, expected))
                    continue

                # Various bin-backed fake payload args (winws/winws2).
                if key_l in (
                    "--dpi-desync-fake-syndata",
                    "--dpi-desync-fake-tls",
                    "--dpi-desync-fake-quic",
                    "--dpi-desync-fake-unknown-udp",
                    "--dpi-desync-split-seqovl-pattern",
                    "--dpi-desync-fake-http",
                    "--dpi-desync-fake-unknown",
                    "--dpi-desync-fakedsplit-pattern",
                    "--dpi-desync-fake-discord",
                    "--dpi-desync-fake-stun",
                    "--dpi-desync-fake-dht",
                    "--dpi-desync-fake-wireguard",
                ):
                    special = _strip_outer_quotes(value_s.strip())
                    if special.startswith("@"):
                        special = special[1:].strip()
                    special = special.lower()
                    if special.startswith("0x") or special.startswith("!") or special.startswith("^"):
                        continue

                    # Only *.bin values are treated as file references here.
                    if not special.endswith(".bin"):
                        continue

                    candidates = _resolve_candidates(value_s)
                    if candidates and (not _exists_any(candidates)):
                        ref = f"{key.strip()}={_norm_slashes(_strip_outer_quotes(value_s).lstrip('@'))}"
                        expected = candidates[0] if candidates else ""
                        k = ref.lower()
                        if k not in seen:
                            seen.add(k)
                            missing.append((ref, expected))
                    continue

                # --blob=name:@path or --blob=name:+offset@path
                if key_l == "--blob":
                    blob_value = _strip_outer_quotes(value_s)
                    if not blob_value or ":" not in blob_value:
                        continue

                    _name, _colon, tail = blob_value.partition(":")
                    tail = tail.strip()
                    if not tail:
                        continue

                    # Hex blobs / inline values.
                    if tail.lower().startswith("0x"):
                        continue

                    file_part = ""
                    if tail.startswith("@"):
                        file_part = tail[1:].strip()
                    elif tail.startswith("+"):
                        at_idx = tail.find("@")
                        if at_idx > 0 and at_idx < len(tail) - 1:
                            file_part = tail[at_idx + 1 :].strip()

                    if not file_part:
                        continue

                    candidates = _resolve_candidates(file_part)
                    if candidates and (not _exists_any(candidates)):
                        ref = f"{key.strip()}={_norm_slashes(blob_value)}"
                        expected = candidates[0] if candidates else ""
                        k = ref.lower()
                        if k not in seen:
                            seen.add(k)
                            missing.append((ref, expected))
                    continue
        except Exception:
            hidden_error()
            return []

        return missing

    @staticmethod
    def _build_validation_report(missing: list[tuple[str, str]]) -> str:
        if not missing:
            return ""

        max_show = 15
        shown = missing[:max_show]
        hidden = len(missing) - len(shown)

        example = shown[0][0] if shown else ""
        if example:
            header = f"Preset содержит ссылки на отсутствующие файлы ({len(missing)}), например: {example}"
        else:
            header = f"Preset содержит ссылки на отсутствующие файлы ({len(missing)}):"

        lines: list[str] = [header]
        for ref, expected in shown:
            if expected:
                lines.append(f"- {ref}  (ожидается: {expected})")
            else:
                lines.append(f"- {ref}")
        if hidden > 0:
            lines.append(f"... и еще {hidden} файл(ов)")
        return "\n".join(lines)

    def _prepare_preset_text_for_launch(self, source_content: str) -> str:
        from winws_runtime.preset_launch_text import prepare_winws2_preset_text_for_launch

        source_is_circular = self._is_circular_preset_text(source_content)
        prepared = prepare_winws2_preset_text_for_launch(
            source_content,
            source_is_circular=source_is_circular,
        )
        return prepared.text

    def _build_winws2_at_config_text(self, prepared_text: str) -> str:
        args = launch_args_from_preset_text(prepared_text)
        if not args:
            return ""
        return "\n".join(shlex.quote(arg) for arg in args) + "\n"

    def _winws2_at_config_dir(self) -> str:
        return os.path.join(str(self.work_dir or ""), "user", "tmp", "winws2_at_config")

    def _winws2_startup_output_dir(self) -> str:
        return os.path.join(str(self.work_dir or ""), "user", "tmp", "winws2_startup_output")

    def _write_winws2_at_config(self, preset_path: str, prepared_text: str) -> str:
        config_text = self._build_winws2_at_config_text(prepared_text)
        digest_source = f"{os.path.abspath(str(preset_path or ''))}\0{config_text}".encode("utf-8", "surrogatepass")
        digest = hashlib.sha1(digest_source).hexdigest()[:20]
        config_dir = self._winws2_at_config_dir()
        os.makedirs(config_dir, exist_ok=True)
        config_path = os.path.join(config_dir, f"winws2_at_{digest}.txt")

        try:
            with open(config_path, "r", encoding="utf-8", errors="replace") as f:
                if f.read() == config_text:
                    prune_at_config_cache(config_dir, config_path, filename_prefix="winws2_at_")
                    return config_path
        except FileNotFoundError:
            pass
        except Exception:
            hidden_error()

        try:
            with open(config_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(config_text)
        except OSError as error:
            # имя выводится из содержимого, поэтому один испорченный на диске файл не давал запустить обход никогда
            # (автоотчёты 22.0.1.97 и .100: «[Errno 22] Invalid argument» при каждом запуске)
            config_path = self._write_config_elsewhere(config_dir, digest, config_text, error)
        prune_at_config_cache(os.path.dirname(config_path), config_path, filename_prefix="winws2_at_")
        return config_path

    @staticmethod
    def _write_config_elsewhere(config_dir: str, digest: str, config_text: str, error: OSError) -> str:
        """Тот же файл под другим именем, а если папка не принимает и его — во временной папке Windows."""
        import tempfile

        for folder in (config_dir, os.path.join(tempfile.gettempdir(), "zapret_winws2_at_config")):
            path = os.path.join(folder, f"winws2_at_{digest}_{os.getpid()}.txt")
            try:
                os.makedirs(folder, exist_ok=True)
                with open(path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(config_text)
            except OSError:
                continue
            log(f"Файл настроек движка не записался ({error}), взят другой: {path}. Диск стоит проверить", "WARNING")
            return path
        raise error

    def _startup_output_path_for_artifact(self, artifact: PreparedPresetArtifact) -> str:
        digest_source = (
            f"{os.path.abspath(str(artifact.preset_path or ''))}\0"
            f"{' '.join(str(arg or '') for arg in artifact.launch_args)}"
        ).encode("utf-8", "surrogatepass")
        digest = hashlib.sha1(digest_source).hexdigest()[:20]
        return os.path.join(self._winws2_startup_output_dir(), f"winws2_startup_{digest}.log")

    @staticmethod
    def _summarize_startup_output(output: str) -> str:
        """Строка вывода winws2, годная для показа пользователю.

        Пустая строка означает "winws2 не сказал ничего по существу": служебный
        баннер версии он печатает всегда, и выдавать его за причину отказа
        нельзя (см. winws_output — единый разбор вывода).
        """
        return relevant_error_line(output, fallback="first")

    @staticmethod
    def _log_full_startup_output(output: str) -> None:
        """Кладёт весь стартовый вывод winws2 в общий лог при неудачном старте."""
        text = str(output or "").strip()
        if not text:
            log(f"{ENGINE_WINWS2} не оставил стартового вывода", "INFO")
            return
        if len(text) > _STARTUP_OUTPUT_LOG_LIMIT:
            # версия движка стоит в начале, а причина отказа — в конце: у пресета с десятками списков до неё 5 КБ,
            # и в отчётах 2026-12-22 её не было
            head = _STARTUP_OUTPUT_LOG_LIMIT // 4
            text_kept = f"{text[:head]} […] {text[-(_STARTUP_OUTPUT_LOG_LIMIT - head):]}"
        else:
            text_kept = text
        log(f"{ENGINE_WINWS2} startup output ({len(text)} B): {text_kept.replace(chr(10), ' | ')}", "INFO")

    def _publish_silent_exit_error(self, exit_code, *, lifetime_seconds: float | None = None) -> None:
        """Диагноз молчаливого отказа: только то, что удалось проверить."""
        report = probe_silent_exit(exe_path=str(self.winws_exe or ""))
        self._set_last_error(
            format_silent_exit_message(
                report,
                exe_name=ENGINE_WINWS2,
                exit_code=exit_code,
                lifetime_seconds=lifetime_seconds,
            ),
            notify=False,
        )
        log(f"Silent exit probe: {report.log_summary()}", "INFO")

    def _set_spawn_exit_error(
        self,
        exit_code: int,
        output: str,
        *,
        lifetime_seconds: float | None = None,
    ) -> None:
        """Сохраняет для UI реальную причину, а не заголовок вывода winws2."""
        diagnosis = diagnose_winws_exit(exit_code, output)
        if diagnosis is not None:
            message = format_winws_exit_diagnosis(diagnosis, exe_name=ENGINE_WINWS2)
            self._set_last_error(message, notify=False)
            log(
                "Diagnosis: "
                f"{diagnosis.cause} | Fix: {diagnosis.solution} | "
                f"win32_error={diagnosis.win32_error} | exit_code={diagnosis.exit_code} | "
                f"exact={diagnosis.cause_is_exact} | auto_fix={diagnosis.auto_fix}",
                "INFO",
            )
            self._log_driver_facts(output)
            return

        from winws_runtime.health.post_mortem import closed_at_start_message

        list_failure = explain_list_registration_failure(output)
        summary = self._summarize_startup_output(output)
        closed = closed_at_start_message(exit_code, output)
        if closed:
            self._set_last_error(f"{ENGINE_WINWS2}: {closed}", notify=False)
        elif list_failure:
            self._set_last_error(f"{ENGINE_WINWS2} не запустился: {list_failure}", notify=False)
        elif summary:
            self._set_last_error(
                f"{ENGINE_WINWS2} завершился сразу (код {exit_code}): {summary[:300]}",
                notify=False,
            )
        elif is_silent_exit(exit_code, output):
            # Собственные сбои winws2 всегда объясняются в выводе, поэтому
            # причину молчаливой смерти ищем вне процесса — по фактам.
            self._publish_silent_exit_error(exit_code, lifetime_seconds=lifetime_seconds)
        elif self._should_retry_fast_switch_spawn_exit_code(int(exit_code or -1)):
            self._set_last_error(self._format_windows_process_init_failure(exit_code), notify=False)
        else:
            self._set_last_error(f"{ENGINE_WINWS2} завершился сразу (код {exit_code})", notify=False)

    @staticmethod
    def _launch_args_files_exist(launch_args: tuple[str, ...]) -> bool:
        if not launch_args:
            return False
        for arg in launch_args:
            value = str(arg or "")
            if value.startswith("@") and len(value) > 1 and not os.path.exists(value[1:]):
                return False
        return True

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
                source_content = read_preset_file_text(p)
            except Exception:
                hidden_error()
                return PreparedPresetArtifact(p, cache_key, "", tuple(), False, f"Preset файл не найден: {p}")

            try:
                normalized_text = self._prepare_preset_text_for_launch(source_content)
                missing = self._collect_missing_preset_references_from_text(normalized_text)
                validation_ok = not missing
                validation_report = "" if validation_ok else self._build_validation_report(missing)
                at_config_path = self._write_winws2_at_config(p, normalized_text)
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
                normalized_text=normalized_text,
                launch_args=(f"@{at_config_path}",),
                validation_ok=validation_ok,
                validation_report=validation_report,
            )

            final_cache_key = preset_cache_key(p)
            if cache_key is not None and final_cache_key == cache_key:
                with self._state_lock:
                    remember_cache_entry(self._prepared_preset_cache, cache_key, artifact)
                return artifact

        return artifact

    def _is_circular_preset_path(self, preset_path: str) -> bool:
        p = str(preset_path or "").strip()
        if not p or not os.path.exists(p):
            return False

        try:
            source_content = read_preset_file_text(p)
        except Exception:
            hidden_error()
            return False

        return self._is_circular_preset_text(source_content)

    @staticmethod
    def _is_circular_preset_text(source_content: str) -> bool:
        from winws_runtime.preset_launch_text import is_winws2_circular_preset_text

        return is_winws2_circular_preset_text(source_content)

    def _stop_process_only_locked(self) -> bool:
        """
        Stops only the running winws2 process.

        Возвращает True, если процесс был и его выход подтверждён.
        """
        try:
            process = self.running_process
            if not (process and self.is_running()):
                return False

            pid = process.pid
            strategy_name = self.current_launch_label or "unknown"
            self._set_runner_state_locked(
                PresetRunnerState.STOPPING,
                preset_path=str(self._preset_file_path or ""),
                strategy_name=str(strategy_name),
                pid=pid,
                reason="stop_process_only",
            )

            log(f"Preset switch: stopping process '{strategy_name}' (PID: {pid})", "INFO")

            stopped = stop_process(process, timeout=_PROCESS_STOP_TIMEOUT_SECONDS)
            if stopped:
                log(f"Process stopped for preset switch, exit confirmed (PID: {pid})", "SUCCESS")
            else:
                log(
                    f"Процесс winws2 не завершился за {_PROCESS_STOP_TIMEOUT_SECONDS:g} с (PID: {pid})",
                    "ERROR",
                )

            self.running_process = None
            self._set_runner_state_locked(
                PresetRunnerState.IDLE,
                preset_path=str(self._preset_file_path or ""),
                strategy_name=str(strategy_name),
                reason="stop_completed",
            )
            return stopped
        except Exception as e:
            log(f"Error stopping process for preset switch: {e}", "ERROR")
            return False

    def run_with_direct_network_access(
        self,
        operation: Callable[[], _DirectResult],
    ) -> _DirectResult:
        """Temporarily pause this exact winws2 process for one direct request.

        Premium HTTPS must not pass through TLS desynchronisation.  The same
        lifecycle lock covers pause, request and restoration, so a preset
        switch or the process monitor cannot create a competing winws2 while
        the direct window is open.
        """

        if not callable(operation):
            raise TypeError("operation must be callable")

        with self._operation_guard():
            if not (self.running_process is not None and self.is_running()):
                return operation()

            preset_path = str(self._preset_file_path or "").strip()
            strategy_name = str(self.current_launch_label or "Preset").strip() or "Preset"
            if not preset_path or not os.path.exists(preset_path):
                from winws_runtime.runtime.direct_network import DirectNetworkAccessError

                raise DirectNetworkAccessError(
                    "Нельзя безопасно приостановить winws2: активный preset не найден."
                )

            log("Premium direct request: temporarily pausing winws2", "INFO")
            if not self._stop_process_only_locked():
                from winws_runtime.runtime.direct_network import DirectNetworkAccessError

                raise DirectNetworkAccessError(
                    "Не удалось безопасно приостановить winws2 для прямого запроса."
                )

            operation_error: BaseException | None = None
            try:
                return operation()
            except BaseException as exc:
                operation_error = exc
                raise
            finally:
                restore_exception: Exception | None = None
                try:
                    restored = self._start_from_preset_file_locked(
                        preset_path,
                        strategy_name,
                        force_cleanup=False,
                        retry_count=0,
                        stable_start_window_seconds=_DIRECT_NETWORK_RESTORE_STABLE_WINDOW_SEC,
                    )
                except Exception as exc:
                    restored = False
                    restore_exception = exc
                if restored:
                    log("Premium direct request: winws2 preset restored", "INFO")
                else:
                    from winws_runtime.runtime.direct_network import DirectNetworkAccessError

                    restore_error = DirectNetworkAccessError(
                        "Прямой запрос завершён, но прежний preset winws2 не восстановился."
                    )
                    cause = restore_exception or operation_error
                    if cause is not None:
                        raise restore_error from cause
                    raise restore_error

    def _clear_process_state_locked(self) -> None:
        self.running_process = None
        self.current_launch_label = None
        self.current_strategy_args = None
        self._last_applied_base_launch_args = ()

    def _prepare_state_for_spawn_locked(self, preset_path: str, strategy_name: str) -> None:
        """Normalize stale runner state before a new spawn attempt."""
        snapshot = self._runner_state.snapshot()
        has_live_process = bool(self.running_process and self.is_running())
        if has_live_process:
            return
        if snapshot.state in (PresetRunnerState.RUNNING, PresetRunnerState.STARTING, PresetRunnerState.STOPPING):
            self._clear_process_state_locked()
            self._set_runner_state_locked(
                PresetRunnerState.IDLE,
                preset_path=preset_path,
                strategy_name=strategy_name,
                reason="stale_state_recovered_before_spawn",
            )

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
            f"Preset changed before winws2 spawn, rebuilding @config: {artifact.preset_path}",
            "INFO",
        )
        return self._compile_preset_artifact(artifact.preset_path)

    def _artifact_for_handoff_locked(self, artifact: PreparedPresetArtifact) -> PreparedPresetArtifact:
        """Build a temporary @config that can coexist with the old winws2 briefly."""
        text = str(getattr(artifact, "normalized_text", "") or "").rstrip()
        if not text:
            return artifact
        handoff_text = f"{text}\n--wf-dup-check=0\n"
        at_config_path = self._write_winws2_at_config(artifact.preset_path, handoff_text)
        return PreparedPresetArtifact(
            preset_path=artifact.preset_path,
            cache_key=None,
            normalized_text=handoff_text,
            launch_args=(f"@{at_config_path}",),
            validation_ok=artifact.validation_ok,
            validation_report=artifact.validation_report,
        )

    def _artifact_for_dry_run_locked(self, artifact: PreparedPresetArtifact) -> PreparedPresetArtifact:
        text = str(getattr(artifact, "normalized_text", "") or "").rstrip()
        if not text:
            return artifact
        dry_run_text = f"{text}\n--wf-dup-check=0\n--dry-run\n"
        at_config_path = self._write_winws2_at_config(artifact.preset_path, dry_run_text)
        return PreparedPresetArtifact(
            preset_path=artifact.preset_path,
            cache_key=None,
            normalized_text=dry_run_text,
            launch_args=(f"@{at_config_path}",),
            validation_ok=artifact.validation_ok,
            validation_report=artifact.validation_report,
        )

    @staticmethod
    def _decode_process_output(data) -> str:
        if isinstance(data, bytes):
            return data.decode("utf-8", errors="replace")
        return str(data or "")

    @staticmethod
    def _should_retry_dry_run_exit_code(exit_code: int) -> bool:
        return classify_spawn_failure(exit_code).is_transient_dll_init

    @staticmethod
    def _should_retry_fast_switch_spawn_exit_code(exit_code: int) -> bool:
        return classify_spawn_failure(exit_code).is_transient_dll_init

    @staticmethod
    def _format_exit_code(exit_code: int | None) -> str:
        try:
            code = int(exit_code)
        except Exception:
            hidden_error()
            return "unknown"
        if code == _STATUS_DLL_INIT_FAILED:
            return f"{code} / 0x{code:08X}"
        return str(code)

    @classmethod
    def _format_windows_process_init_failure(cls, exit_code: int | None) -> str:
        return (
            f"{ENGINE_WINWS2} не запустился: Windows не смогла инициализировать DLL "
            f"(код {cls._format_exit_code(exit_code)})"
        )

    def _run_preset_dry_run_locked(
        self,
        artifact: PreparedPresetArtifact,
        strategy_name: str,
        *,
        preset_switch: bool,
        notify_failure: bool,
    ) -> bool:
        dry_run_artifact = self._artifact_for_dry_run_locked(artifact)
        if not dry_run_artifact.launch_args:
            return True

        cmd = [self.winws_exe, *dry_run_artifact.launch_args]
        attempts = _TRANSIENT_DRY_RUN_RETRIES + 1
        crashed = 0
        for attempt in range(attempts):
            try:
                result = run_engine_check(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    startupinfo=self._create_startup_info(),
                    creationflags=ENGINE_CREATION_FLAGS,
                    cwd=self.work_dir,
                    timeout=DRY_RUN_TIMEOUT_S,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                log(dry_run_timeout_text(ENGINE_WINWS2), "WARNING")
                return True
            except Exception as exc:
                message = f"Preset dry-run failed: {exc}"
                self._last_spawn_exit_code = None
                self._last_spawn_stderr = message
                log(message, "INFO")
                diagnosis = diagnose_startup_error(exc, self.winws_exe, only_checking=True)
                log(diagnosis, "INFO")  # ошибку с этой же причиной говорит конец всей операции
                self._set_last_error(f"{EXE_NAME_WINWS2} не запустился. {diagnosis_sentence(diagnosis)}", notify=False)
                return False

            output = "\n".join(
                part.strip()
                for part in (
                    self._decode_process_output(getattr(result, "stdout", b"")),
                    self._decode_process_output(getattr(result, "stderr", b"")),
                )
                if part and part.strip()
            )
            self._last_spawn_exit_code = int(getattr(result, "returncode", -1))
            self._last_spawn_stderr = output
            if self._last_spawn_exit_code == 0:
                if crashed:
                    log(f"Проверка пресета прошла со второй попытки: падение {ENGINE_WINWS2} было случайным", "INFO")
                return True
            if is_random_crash(self._last_spawn_exit_code):
                crashed += 1
                if crashed == 1:
                    report_check_crash(EXE_NAME_WINWS2, self._last_spawn_exit_code)
                    said = f"его последние слова: {output[-300:]}" if output else "до своей первой строки"
                    log(f"{ENGINE_WINWS2} упал на проверке пресета (0x{self._last_spawn_exit_code & 0xFFFFFFFF:08X}), {said} — "
                        "проверяем ещё раз", "WARNING")
                    continue
                break
            if (
                attempt < attempts - 1
                and self._should_retry_dry_run_exit_code(self._last_spawn_exit_code)
            ):
                log(
                    "Preset dry-run hit transient Windows process init error "
                    f"(code: {self._last_spawn_exit_code}), "
                    f"retrying attempt {attempt + 2}/{attempts}",
                    "WARNING",
                )
                continue
            break

        if not crashed:
            report_check_crash(EXE_NAME_WINWS2, self._last_spawn_exit_code)
        output_summary = self._summarize_startup_output(output)
        log(
            f"Preset dry-run failed before winws2 start (code: {self._last_spawn_exit_code})"
            + (f": {output_summary[:300]}" if output_summary else ""),
            "WARNING",
        )
        self._log_full_startup_output(output)
        self._set_runner_state_locked(
            PresetRunnerState.FAILED,
            preset_path=artifact.preset_path,
            strategy_name=strategy_name,
            error=output,
            reason="dry_run_failed_before_spawn",
            publish_failure=False,
        )
        list_failure = explain_list_registration_failure(output)
        if list_failure:
            self._set_last_error(f"Проверка пресета через winws2 не прошла: {list_failure}", notify=False)
        elif output_summary:
            self._set_last_error(
                f"Проверка пресета через winws2 не прошла (код {self._last_spawn_exit_code}): "
                f"{output_summary[:300]}",
                notify=False,
            )
        elif is_silent_exit(self._last_spawn_exit_code, output):
            self._publish_silent_exit_error(self._last_spawn_exit_code)
        else:
            self._set_last_error(
                f"Проверка пресета через winws2 не прошла (код {self._last_spawn_exit_code})",
                notify=False,
            )
        return False

    def _restore_process_state_locked(
        self,
        *,
        process,
        preset_path: str,
        strategy_name: str | None,
        strategy_args,
    ) -> None:
        self.running_process = process
        self._preset_file_path = preset_path
        self.current_launch_label = strategy_name
        self.current_strategy_args = list(strategy_args or ())

    def _stop_previous_process_after_handoff_locked(self, process, strategy_name: str, preset_path: str) -> None:
        """Stop the old process after the replacement has already started."""
        if process is None:
            return
        try:
            pid = int(getattr(process, "pid", 0) or 0)
        except Exception:
            hidden_error()
            pid = 0
        try:
            if process.poll() is not None:
                return
        except Exception:
            hidden_error()

        label = str(strategy_name or "previous")
        log(f"Preset switch handoff: stopping previous process '{label}' (PID: {pid})", "INFO")
        try:
            if stop_process(process, timeout=_PROCESS_STOP_TIMEOUT_SECONDS):
                log(f"Previous preset process stopped after handoff, exit confirmed (PID: {pid})", "SUCCESS")
                return
            log(
                f"Previous preset process did not exit after handoff (PID: {pid}, preset={preset_path})",
                "ERROR",
            )
        except Exception as exc:
            log(f"Error stopping previous process after preset handoff: {exc}", "WARNING")

    @staticmethod
    def _safe_file_sha1(path: str) -> str:
        try:
            h = hashlib.sha1()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            return h.hexdigest()
        except Exception:
            hidden_error()
            return ""

    def _log_winws2_launch_command(self, *, cmd: list[str], artifact: PreparedPresetArtifact) -> None:
        try:
            command_line = subprocess.list2cmdline([str(part) for part in cmd])
        except Exception:
            hidden_error()
            command_line = " ".join(str(part) for part in cmd)

        log(f"Winws2 launch command: {command_line}", "INFO")
        log(f"Winws2 launch cwd: {self.work_dir}", "INFO")

        for arg in artifact.launch_args:
            value = str(arg or "")
            if not value.startswith("@") or len(value) <= 1:
                continue

            config_path = value[1:]
            try:
                size = os.path.getsize(config_path)
            except Exception:
                hidden_error()
                size = -1
            digest = self._safe_file_sha1(config_path)
            digest_part = f", sha1={digest}" if digest else ""
            log(
                "Winws2 launch @config: "
                f"path={config_path}, bytes={size}{digest_part}, source={artifact.preset_path}",
                "INFO",
            )
        try:
            log(f"Winws2 startup output: {self._startup_output_path_for_artifact(artifact)}", "DEBUG")
        except Exception:
            hidden_error()

    def _spawn_process_locked(
        self,
        artifact: PreparedPresetArtifact,
        strategy_name: str,
        *,
        preset_switch: bool,
        notify_failure: bool = True,
        stable_start_window_seconds: float = 1.0,
    ) -> bool:
        """One quiet spawn attempt.

        Failure details go to `_last_spawn_exit_code` / `_last_spawn_stderr` and
        `last_error`; nothing is published to the user here. The operation-level
        caller (start_from_preset_file / switch_preset_file_fast) decides what
        the user sees after all retries. `notify_failure` is kept for signature
        compatibility and no longer controls publication.
        """
        if not artifact.launch_args:
            message = "Не удалось подготовить аргументы запуска из preset файла"
            self._set_last_error(message, notify=False)
            if preset_switch:
                log("Cannot start from preset: no launch arguments produced", "WARNING")
            else:
                log(message, "WARNING")
            return False

        cmd = [self.winws_exe, *artifact.launch_args]
        start_label = "Preset switch" if preset_switch else "Starting"

        log(f"{start_label}: starting from preset {artifact.preset_path}", "INFO")
        self._log_winws2_launch_command(cmd=cmd, artifact=artifact)
        if not preset_switch:
            log(f"Strategy: {strategy_name}", "INFO")

        if not self._run_preset_dry_run_locked(
            artifact,
            strategy_name,
            preset_switch=preset_switch,
            notify_failure=notify_failure,
        ):
            return False

        if artifact.normalized_text and not self._launch_args_files_exist(artifact.launch_args):
            log("Файл настроек движка пропал между записью и запуском, записан заново", "INFO")
            self._write_winws2_at_config(artifact.preset_path, artifact.normalized_text)

        try:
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
                log(f"Не удалось открыть файл стартового вывода winws2: {exc}", "DEBUG")

            self._prepare_state_for_spawn_locked(artifact.preset_path, strategy_name)
            self._set_runner_state_locked(
                PresetRunnerState.STARTING,
                preset_path=artifact.preset_path,
                strategy_name=strategy_name,
                reason="preset_switch_start" if preset_switch else "start_from_preset",
            )
            spawned_at = time.monotonic()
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

            # Подтверждение запуска — строка готовности из вывода самого winws2,
            # а не «процесс прожил секунду». Без файла вывода подтвердить
            # готовность нечем: остаётся проверка, что процесс не умер сразу.
            start_outcome = wait_engine_ready(
                self.running_process,
                startup_output_path if startup_output_file is not None else "",
                settle=min(float(stable_start_window_seconds), DEFAULT_SETTLE_SECONDS),
                alive_window=stable_start_window_seconds,
            )

            if start_outcome.started:
                if start_outcome.reason == REASON_ALIVE_WITHOUT_MARKER:
                    log(
                        f"{ENGINE_WINWS2} жив, но не сообщил о готовности за "
                        f"{start_outcome.elapsed:.1f} с; считаем запуск состоявшимся",
                        "INFO",
                    )
                else:
                    log(
                        f"{ENGINE_WINWS2} подтвердил готовность за {start_outcome.elapsed:.2f} с",
                        "DEBUG",
                    )
                self._set_runner_state_locked(
                    PresetRunnerState.RUNNING,
                    preset_path=artifact.preset_path,
                    strategy_name=strategy_name,
                    pid=self.running_process.pid,
                    reason="start_confirmed",
                )
                if preset_switch:
                    log(f"Preset switch successful (PID: {self.running_process.pid})", "SUCCESS")
                else:
                    log(f"Strategy '{strategy_name}' started from preset (PID: {self.running_process.pid})", "SUCCESS")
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
            lifetime_seconds = max(0.0, time.monotonic() - spawned_at)
            # A single failed attempt is not yet a failed operation: retries may
            # follow, so log at INFO and defer the one ERROR (the program reports every
            # WARNING and ERROR by itself, with the lines around it) to
            # _publish_final_launch_failure at the end of the whole operation.
            if preset_switch:
                if self._should_retry_fast_switch_spawn_exit_code(int(exit_code or -1)):
                    log(
                        f"{self._format_windows_process_init_failure(exit_code)}. "
                        "Процесс завершился сразу после старта",
                        "INFO",
                    )
                else:
                    log(f"Preset switch failed: process exited (code: {exit_code})", "INFO")
            else:
                log(f"Strategy '{strategy_name}' exited immediately (code: {exit_code})", "INFO")

            stderr_output = self._read_startup_output_file(startup_output_path)
            startup_summary = self._summarize_startup_output(stderr_output)
            if startup_summary:
                log(f"Error: {startup_summary[:500]}", "INFO")
            # Полный вывод — единственный шанс разобрать обращение постфактум:
            # файл tmp/winws2_startup_output перезаписывается следующим стартом,
            # а лог остаётся у пользователя.
            self._log_full_startup_output(stderr_output)

            self._last_spawn_exit_code = int(exit_code)
            self._last_spawn_stderr = str(stderr_output or "")
            self._set_runner_state_locked(
                PresetRunnerState.FAILED,
                preset_path=artifact.preset_path,
                strategy_name=strategy_name,
                error=str(stderr_output or ""),
                reason="process_exited_during_start",
                publish_failure=False,
            )

            # Обычный старт и быстрое переключение обязаны выдавать одинаково
            # подробный диагноз. В выводе winws2 первой идёт строка версии, а
            # настоящая ошибка WinDivert обычно находится в конце.
            self._set_spawn_exit_error(
                int(exit_code),
                stderr_output,
                lifetime_seconds=lifetime_seconds,
            )

            self._clear_process_state_locked()
            if artifact.preset_path and not preset_switch:
                self._preset_file_path = None
            return False

        except Exception as e:
            # в смене пресета прежний движок ещё работает, и это не помеха
            diagnosis = diagnose_startup_error(e, self.winws_exe, only_checking=preset_switch)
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
            self._last_spawn_exit_code = None
            self._last_spawn_stderr = ""
            import traceback
            log(traceback.format_exc(), "DEBUG")
            self._clear_process_state_locked()
            if not preset_switch:
                self._preset_file_path = None
            return False

    def adopt_running_engine(self) -> bool:
        """Принять работающий движок из своей папки, которого этот раннер не запускал.

        Он остаётся после самообновления, которое движок не меняло, и после
        выхода программы без остановки обхода. Принятый движок заменяется
        своим через бесшовную передачу (``switch_preset_file_fast``): новый
        стартует рядом из пресета, старый гасится после — обход не рвётся,
        а работает уже свежий движок со своими lua и пресетом.
        """
        from winws_runtime.runtime.process_probe import find_expected_winws_processes

        with self._operation_guard():
            if self.running_process is not None and self.is_running():
                return False
            records = find_expected_winws_processes(self.winws_exe)
            for record in records:
                adopted = adopt_engine_process(record.pid, self.winws_exe)
                if adopted is None:
                    continue
                self.running_process = adopted
                # the runner now holds a running engine, and its state says so: with the state left «idle» every
                # later stop of it (a failed hand-over falls back to stop and start) raised «idle -> stopping»,
                # and the adopted engine kept running beside the new one (auto reports 2026-12-21)
                self._set_runner_state_locked(
                    PresetRunnerState.STARTING, pid=record.pid, reason="adopt_running_engine", allow_same=True
                )
                self._set_runner_state_locked(PresetRunnerState.RUNNING, pid=record.pid, reason="adopted_running_engine")
                self._adopted_extra_pids = [item.pid for item in records if item.pid != record.pid]
                log(f"Принят работающий движок PID={record.pid}: передача без разрыва", "INFO")
                return True
        return False

    def stop_extra_adopted_engines(self) -> None:
        """Остановить лишние копии движка, найденные при приёме (их не должно быть)."""
        pids = list(getattr(self, "_adopted_extra_pids", ()) or ())
        self._adopted_extra_pids = []
        for pid in pids:
            process = adopt_engine_process(pid, self.winws_exe)
            if process is not None:
                log(f"Лишняя копия движка PID={pid} останавливается", "INFO")
                stop_process(process, timeout=_PROCESS_STOP_TIMEOUT_SECONDS)
                process.close()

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
                for line in (artifact.validation_report or "").splitlines():
                    if line.strip():
                        log(line, "ERROR")
                try:
                    self._set_last_error((artifact.validation_report or "").splitlines()[0].strip(), notify=False)
                except Exception:
                    hidden_error()
                    self._set_last_error("Preset содержит ссылки на отсутствующие файлы", notify=False)
                return False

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
                for line in (artifact.validation_report or "").splitlines():
                    if line.strip():
                        log(line, "ERROR")
                try:
                    self._set_last_error((artifact.validation_report or "").splitlines()[0].strip(), notify=False)
                except Exception:
                    hidden_error()
                    self._set_last_error("Preset содержит ссылки на отсутствующие файлы", notify=False)
                return False

            if callable(is_current) and not bool(is_current()):
                log("Fast preset switch skipped before spawn: request is stale", "DEBUG")
                return True

            applied_args = tuple(getattr(self, "_last_applied_base_launch_args", ()) or ())
            if (
                applied_args
                and self.running_process is not None
                and self.is_running()
                and tuple(artifact.launch_args) == applied_args
            ):
                log("Fast preset switch пропущен: @config идентичен применённому", "INFO")
                return True

            old_process = self.running_process if self.running_process and self.is_running() else None
            old_preset_path = str(self._preset_file_path or "")
            old_strategy_name = getattr(self, "current_launch_label", None)
            old_strategy_args = tuple(getattr(self, "current_strategy_args", None) or ())

            self._preset_file_path = preset_path
            spawn_artifact = self._artifact_for_handoff_locked(artifact) if old_process is not None else artifact
            success = self._spawn_process_locked(
                spawn_artifact,
                strategy_name,
                preset_switch=True,
                notify_failure=False,
            )
            if old_process is not None:
                if success:
                    self._stop_previous_process_after_handoff_locked(
                        old_process,
                        str(old_strategy_name or "unknown"),
                        old_preset_path,
                    )
                else:
                    self._restore_process_state_locked(
                        process=old_process,
                        preset_path=old_preset_path,
                        strategy_name=old_strategy_name,
                        strategy_args=old_strategy_args,
                    )
                    if is_leaving_driver(self._last_spawn_exit_code) and not self._others_hold_driver():
                        return self._switch_after_driver_leaves_locked(preset_path, strategy_name)
                    if not self._should_retry_fast_switch_spawn_exit_code(
                        int(self._last_spawn_exit_code or -1)
                    ):
                        return False
                    if callable(is_current) and not bool(is_current()):
                        log("Fast preset switch retry skipped: request is stale", "DEBUG")
                        return True
                    log(
                        f"{self._format_windows_process_init_failure(self._last_spawn_exit_code)}. "
                        "Повторяем запуск перед остановкой старого процесса",
                        "WARNING",
                    )
                    self._preset_file_path = preset_path
                    retry_artifact = self._artifact_for_handoff_locked(
                        self._refresh_artifact_if_source_changed_locked(artifact)
                    )
                    success = self._spawn_process_locked(
                        retry_artifact,
                        strategy_name,
                        preset_switch=True,
                        notify_failure=False,
                    )
                    if success:
                        self._stop_previous_process_after_handoff_locked(
                            old_process,
                            str(old_strategy_name or "unknown"),
                            old_preset_path,
                        )
                    else:
                        self._restore_process_state_locked(
                            process=old_process,
                            preset_path=old_preset_path,
                            strategy_name=old_strategy_name,
                            strategy_args=old_strategy_args,
                        )
                        return False
            if not success:
                success = self._retry_fast_switch_after_failed_spawn_locked(
                    artifact,
                    strategy_name,
                )
            if success:
                self._last_applied_base_launch_args = tuple(artifact.launch_args)
        return success

    @staticmethod
    def _others_hold_driver() -> bool:
        from winws_runtime.health.launch_conflicts import find_windivert_holder_processes

        return bool(find_windivert_holder_processes())

    def _switch_after_driver_leaves_locked(self, preset_path: str, strategy_name: str) -> bool:
        """Драйвер другой программы выгружают, и держит его только наш прежний движок.

        Человек запускал рядом чужую сборку zapret, наш движок работал через её драйвер; сборку закрыли, и драйвер
        ждёт, пока его отпустят. Новый движок рядом со старым не запустится ни с какой попытки (22.0.1.108, 2026-12-25:
        два человека не могли сменить пресет) — сначала останавливается старый.
        """
        log("Драйвер обхода выгружается, и держит его только прежний движок: останавливаем его и запускаем новый", "INFO")
        if not self._stop_process_only_locked():
            return False
        wait_leaving_drivers()
        return self._start_from_preset_file_locked(preset_path, strategy_name, force_cleanup=True, retry_count=1)

    def _fast_switch_process_init_retry_allowed(self, exit_code: int) -> bool:
        """Hook общего fast-switch retry: winws2 повторяет и DLL-init провалы."""
        return self._should_retry_fast_switch_spawn_exit_code(exit_code)

    def _log_fast_switch_retry_reason(self, exit_code: int) -> None:
        """Hook: winws2 различает DLL-init провал и WinDivert-конфликт в логе."""
        if self._should_retry_fast_switch_spawn_exit_code(exit_code):
            log(
                f"{self._format_windows_process_init_failure(exit_code)}. "
                "Повторяем запуск после восстановления WinDivert",
                "WARNING",
            )
        else:
            log(
                "Fast preset switch hit WinDivert conflict, retrying inside switch after cleanup",
                "WARNING",
            )

    def _spawn_fast_switch_retry_locked(self, artifact: PreparedPresetArtifact, strategy_name: str) -> bool:
        """Hook общего fast-switch retry: spawn в режиме preset_switch."""
        return bool(
            self._spawn_process_locked(
                artifact,
                strategy_name,
                preset_switch=True,
                notify_failure=False,
            )
        )

    def start_from_preset_file(
        self,
        preset_path: str,
        strategy_name: str = "Preset",
        _force_cleanup: bool = False,
        _retry_count: int = 0,
        _stable_start_window_seconds: float = 1.0,
    ) -> bool:
        """
        Запускает движок Zapret 2 из выбранного preset-файла.

        Это основной путь для обычного запуска zapret2_mode: берём готовый
        preset-файл, а не собираем аргументы из старых категорий.

        Важно: изменения preset-файла применяет runtime preset coordinator.
        Runner не следит за файлом сам, чтобы не было двух перезапусков подряд.

        Args:
            preset_path: путь к preset-файлу
            strategy_name: имя для логов

        Returns:
            True, если запуск прошёл успешно
        """
        if not os.path.exists(preset_path):
            log(f"Preset file not found: {preset_path}", "WARNING")
            self._set_last_error(f"Preset файл не найден: {preset_path}", notify=False)
            self._publish_final_launch_failure(
                launch_method=ZAPRET2_MODE,
                fallback_message=f"{ENGINE_WINWS2} не запустился",
            )
            return False

        self._set_last_error(None)

        with self._operation_guard():
            success = self._start_from_preset_file_locked(
                preset_path,
                strategy_name,
                force_cleanup=bool(_force_cleanup),
                retry_count=int(_retry_count),
                stable_start_window_seconds=float(_stable_start_window_seconds),
            )

        if not success:
            # Single user-facing publication for the whole operation,
            # after every retry inside the locked flow has been exhausted.
            self._publish_final_launch_failure(
                launch_method=ZAPRET2_MODE,
                fallback_message=f"{ENGINE_WINWS2} не запустился",
            )
        return success

    def _resolve_cleanup_required_before_spawn(
        self,
        *,
        force_cleanup: bool,
    ) -> bool:
        cleanup_required = bool(force_cleanup)

        if self.running_process and self.is_running():
            log("Stopping previous process before starting new one", "INFO")
            self._stop_process_only_locked()
            cleanup_required = True

        # Свои winws, которых этот runner не держит (остались от прошлого
        # запуска программы). Чужие winws из других папок нас не касаются.
        if has_own_winws_process():
            cleanup_required = True

        return cleanup_required

    def _perform_cleanup_before_spawn_locked(self, *, cleanup_required: bool) -> None:
        if cleanup_required:
            self._stop_own_engine_processes()
        else:
            log("Fast start: cleanup skipped (no own winws processes)", "DEBUG")

    # Историческая формулировка zapret2 для системной ошибки без ретрая.
    _WINDIVERT_SYSTEM_ERROR_NO_RETRY_LOG_MESSAGE = "WinDivert system error detected — retry will not help"

    # Сколько раз повторять запуск, если мешают фильтры прошлого экземпляра.
    _WINDIVERT_CONFLICT_MAX_RETRIES = 2

    def _relaunch_after_failed_spawn_locked(
        self,
        preset_path: str,
        strategy_name: str,
        *,
        retry_count: int,
        stable_start_window_seconds: float,
        cleanup_required: bool = False,
    ) -> bool:
        """Hook общей retry-оркестрации: повторный запуск winws2 после восстановления.

        `force_cleanup=True` вместе с `retry_count > 0` означает повтор после
        сбоя, связанного с драйвером: перед запуском выполняется восстановление.
        """
        return self._start_from_preset_file_locked(
            preset_path,
            strategy_name,
            force_cleanup=True,
            retry_count=retry_count + 1,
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
        cleanup_required: bool = False,
    ):
        """Hook: winws2 один раз повторяет DLL-init провал (0xC0000142) и
        молчаливое завершение с кодом 1 (симметрично winws1).

        Оба случая — разовые сбои самого запуска процесса: драйвер и его
        служба тут ни при чём, поэтому повтор идёт сразу, без восстановления.
        """
        if retry_count == 0 and self._should_retry_fast_switch_spawn_exit_code(exit_code):
            log(
                f"{self._format_windows_process_init_failure(exit_code)}. Повторяем запуск",
                "WARNING",
            )
            return self._respawn_after_transient_process_failure_locked(
                preset_path,
                strategy_name,
                retry_count=retry_count,
                stable_start_window_seconds=stable_start_window_seconds,
            )
        if retry_count == 0 and is_silent_exit(exit_code, stderr_output):
            log(
                "Winws2 exited with code 1 without diagnostic output after dry-run passed; retrying once",
                "WARNING",
            )
            return self._respawn_after_transient_process_failure_locked(
                preset_path,
                strategy_name,
                retry_count=retry_count,
                stable_start_window_seconds=stable_start_window_seconds,
            )
        return None

    def _respawn_after_transient_process_failure_locked(
        self,
        preset_path: str,
        strategy_name: str,
        *,
        retry_count: int,
        stable_start_window_seconds: float,
    ) -> bool:
        return self._start_from_preset_file_locked(
            preset_path,
            strategy_name,
            force_cleanup=False,
            retry_count=retry_count + 1,
            stable_start_window_seconds=stable_start_window_seconds,
        )

    def _retry_hook_conflict_and_tail_locked(
        self,
        preset_path: str,
        strategy_name: str,
        *,
        exit_code: int,
        stderr_output: str,
        retry_count: int,
        stable_start_window_seconds: float,
        cleanup_required: bool = False,
    ) -> bool:
        """Hook: повторы winws2 при конфликте WinDivert, каждый после восстановления.

        Повтор нужен и тогда, когда перед запуском уже останавливали прежний
        winws: именно сразу после остановки Windows ещё не успевает убрать его
        фильтры, и новый запуск натыкается на них.
        """
        if (
            retry_count < self._WINDIVERT_CONFLICT_MAX_RETRIES
            and self._is_windivert_conflict_error(stderr_output, exit_code)
        ):
            log(
                "WinDivert conflict detected, retrying after recovery "
                f"({retry_count + 1}/{self._WINDIVERT_CONFLICT_MAX_RETRIES})",
                "INFO",
            )
            return self._relaunch_after_failed_spawn_locked(
                preset_path,
                strategy_name,
                retry_count=retry_count,
                stable_start_window_seconds=stable_start_window_seconds,
            )

        return False

    def _start_from_preset_file_locked(
        self,
        preset_path: str,
        strategy_name: str,
        *,
        force_cleanup: bool,
        retry_count: int,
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
            for line in (artifact.validation_report or "").splitlines():
                if line.strip():
                    log(line, "WARNING")
            try:
                self._set_last_error((artifact.validation_report or "").splitlines()[0].strip(), notify=False)
            except Exception:
                hidden_error()
                self._set_last_error("Preset содержит ссылки на отсутствующие файлы", notify=False)
            return False

        if force_cleanup and retry_count > 0:
            # Повтор после сбоя, связанного с драйвером: свои winws остановлены
            # с подтверждением, неиспользуемый драйвер выгружен.
            cleanup_required = True
            self._recover_windivert()
        else:
            cleanup_required = self._resolve_cleanup_required_before_spawn(
                force_cleanup=force_cleanup,
            )
            self._perform_cleanup_before_spawn_locked(cleanup_required=cleanup_required)
        if not self._ensure_windivert_ready_before_spawn():
            return self._fail_spawn_for_windivert_readiness(context="spawn")

        self._preset_file_path = preset_path
        success = self._spawn_process_locked(
            artifact,
            strategy_name,
            preset_switch=False,
            stable_start_window_seconds=stable_start_window_seconds,
        )
        if success:
            self._last_applied_base_launch_args = tuple(artifact.launch_args)
            return True

        return self._maybe_retry_after_failed_spawn_locked(
            preset_path,
            strategy_name,
            cleanup_required=cleanup_required,
            retry_count=retry_count,
            stable_start_window_seconds=stable_start_window_seconds,
        )

    def stop_background_watchers(self) -> None:
        return None

    def stop(self, *, cleanup_services: bool = True) -> bool:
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
