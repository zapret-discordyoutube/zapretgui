from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import os
import re
import threading
from utils.hidden_errors import hidden_error


_INLINE_ARG_SPLIT_RE = re.compile(r"(?<=\S)\s+(?=--)")


# Сколько ждать проверку пресета (--dry-run). Она лишь находит ошибку в пресете заранее, поэтому опоздавшая проверка
# запуску не мешает. Отчёты 2026-12-21…23: 26 человек остались без обхода, потому что за прежние 6 с движок на занятом
# компьютере (сразу после включения, при проверке файлов антивирусом) не успел ответить.
DRY_RUN_TIMEOUT_S = 15.0


def dry_run_timeout_text(engine: str) -> str:
    """Строка журнала об опоздавшей проверке; с занятостью компьютера: по ней видно, завис движок или занята машина."""
    try:
        import psutil

        load = f"процессор занят на {psutil.cpu_percent(interval=0.3):.0f} %, память на {psutil.virtual_memory().percent:.0f} %"
    except Exception:
        hidden_error()
        load = "занятость компьютера неизвестна"
    return f"Проверка пресета через {engine} не успела за {DRY_RUN_TIMEOUT_S:.0f} с ({load}) — запускаем без неё"


def _split_launch_line(raw_line: str) -> list[str]:
    """Split a preset line into one or more CLI arguments.

    Circular/source presets may store several `--...` arguments on one line to
    keep a single logical strategy together. `subprocess.Popen()` still expects
    every CLI argument as a separate list item, so we split only on whitespace
    that introduces the next `--` argument.
    """
    stripped = str(raw_line or "").strip()
    if not stripped:
        return []
    if not stripped.startswith("--"):
        return [stripped]
    return [part.strip() for part in _INLINE_ARG_SPLIT_RE.split(stripped) if part.strip()]


def launch_args_from_preset_text(content: str) -> list[str]:
    """Собирает argv из текста выбранного preset-файла.

    Ведущий BOM (U+FEFF от «UTF-8 с BOM» в Блокноте) — это часть кодировки
    файла, а не текста пресета: str.strip() его не убирает, и без явного
    снятия он прилипал бы к первой опции. Проверка пресета снимает его так же.
    """
    text = str(content or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    args: list[str] = []
    # Только «\n», как у парсера: splitlines() делил бы ещё по \x0b/\x85/\u2028.
    for raw in text.split("\n"):
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            continue
        args.extend(_split_launch_line(stripped))
    return args

@dataclass(frozen=True)
class PreparedPresetArtifact:
    preset_path: str
    cache_key: tuple[object, ...] | None
    normalized_text: str
    launch_args: tuple[str, ...]
    validation_ok: bool
    validation_report: str


class PresetRunnerState(str, Enum):
    IDLE = "idle"
    STOPPING = "stopping"
    STARTING = "starting"
    RUNNING = "running"
    FAILED = "failed"


@dataclass(frozen=True)
class PresetRunnerStateSnapshot:
    state: PresetRunnerState
    generation: int
    preset_path: str
    strategy_name: str
    pid: int | None
    error: str
    reason: str


class PresetRunnerStateMachine:
    _ALLOWED: dict[PresetRunnerState, set[PresetRunnerState]] = {
        PresetRunnerState.IDLE: {PresetRunnerState.STARTING, PresetRunnerState.FAILED},
        PresetRunnerState.STOPPING: {PresetRunnerState.IDLE, PresetRunnerState.STARTING, PresetRunnerState.FAILED},
        PresetRunnerState.STARTING: {PresetRunnerState.RUNNING, PresetRunnerState.FAILED, PresetRunnerState.IDLE},
        PresetRunnerState.RUNNING: {
            PresetRunnerState.STARTING,
            PresetRunnerState.STOPPING,
            PresetRunnerState.FAILED,
            PresetRunnerState.IDLE,
        },
        # Неудачная смена пресета оставляет прежний winws живым: «Стоп» из FAILED
        # обязан пройти через STOPPING, иначе переход падал бы исключением и
        # собственная остановка runner-а (драйвер, состояние) пропускалась.
        PresetRunnerState.FAILED: {PresetRunnerState.IDLE, PresetRunnerState.STARTING, PresetRunnerState.STOPPING},
    }

    def __init__(self) -> None:
        self._generation = 0
        self._snapshot = PresetRunnerStateSnapshot(
            state=PresetRunnerState.IDLE,
            generation=0,
            preset_path="",
            strategy_name="",
            pid=None,
            error="",
            reason="initialized",
        )

    def snapshot(self) -> PresetRunnerStateSnapshot:
        return self._snapshot

    def transition(
        self,
        target: PresetRunnerState,
        *,
        preset_path: str = "",
        strategy_name: str = "",
        pid: int | None = None,
        error: str = "",
        reason: str = "",
        allow_same: bool = False,
    ) -> PresetRunnerStateSnapshot:
        current = self._snapshot.state
        if target == current and not allow_same:
            return self._snapshot

        allowed = self._ALLOWED.get(current, set())
        if target != current and target not in allowed:
            raise RuntimeError(f"Invalid preset runner state transition: {current.value} -> {target.value}")

        self._generation += 1
        self._snapshot = PresetRunnerStateSnapshot(
            state=target,
            generation=self._generation,
            preset_path=str(preset_path or ""),
            strategy_name=str(strategy_name or ""),
            pid=pid,
            error=str(error or ""),
            reason=str(reason or ""),
        )
        return self._snapshot


def preset_cache_key(path: str) -> tuple[object, ...] | None:
    p = str(path or "").strip()
    if not p:
        return None
    try:
        stat = os.stat(p)
    except Exception:
        hidden_error()
        return None

    digest = ""
    try:
        h = hashlib.blake2b(digest_size=16)
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        digest = h.hexdigest()
    except Exception:
        hidden_error()
        digest = ""

    return (os.path.normcase(p), int(stat.st_mtime_ns), int(stat.st_size), digest)


def remember_cache_entry(cache: dict, key, value, max_entries: int = 128) -> None:
    if key is None:
        return
    cache[key] = value
    if len(cache) <= max_entries:
        return
    try:
        oldest_key = next(iter(cache))
        cache.pop(oldest_key, None)
    except Exception:
        hidden_error()


AT_CONFIG_MAX_FILES = 64

# Файлы, которые этот запуск программы записал или взял последними: уборка их не трогает, что бы ни говорили часы. Запуск
# пишет два файла подряд — для движка и для пробной проверки (--dry-run), и уборка после второго удаляла первый, если он
# оказывался «самым старым»: часы компьютера сбиты назад или выбран давно не нужный пресет. Движок тогда отвечал
# «could not load config file» (автоотчёты 22.0.1.130: трое, у двоих неверная дата — обход не включался, у третьего
# сорвалась передача работы новому движку).
_IN_USE_FILES = 16
_in_use: dict[str, None] = {}
_in_use_lock = threading.Lock()


def _remember_in_use(norm_path: str) -> set[str]:
    with _in_use_lock:
        _in_use.pop(norm_path, None)
        _in_use[norm_path] = None
        while len(_in_use) > _IN_USE_FILES:
            _in_use.pop(next(iter(_in_use)))
        return set(_in_use)


def prune_at_config_cache(
    config_dir: str,
    keep_path: str,
    *,
    filename_prefix: str,
    max_files: int = AT_CONFIG_MAX_FILES,
) -> None:
    try:
        limit = max(1, int(max_files))
    except Exception:
        hidden_error()
        limit = AT_CONFIG_MAX_FILES

    keep_norm = os.path.normcase(os.path.abspath(str(keep_path or "")))
    in_use = _remember_in_use(keep_norm)
    entries: list[tuple[bool, int, str, str]] = []

    try:
        with os.scandir(config_dir) as scan:
            for entry in scan:
                if not entry.is_file():
                    continue
                if not entry.name.startswith(filename_prefix) or not entry.name.endswith(".txt"):
                    continue
                try:
                    stat = entry.stat()
                except OSError:
                    continue
                path = os.path.abspath(entry.path)
                norm = os.path.normcase(path)
                entries.append((norm in in_use, int(stat.st_mtime_ns), entry.name, path))
    except OSError:
        return

    if len(entries) <= limit:
        return

    has_keep = any(is_keep for is_keep, _mtime, _name, _path in entries)
    keep_count = max(0, limit - sum(is_keep for is_keep, _mtime, _name, _path in entries))
    newest = sorted(
        (item for item in entries if not item[0]),
        key=lambda item: (item[1], item[2]),
        reverse=True,
    )[:keep_count]
    allowed = {os.path.normcase(os.path.abspath(path)) for _is_keep, _mtime, _name, path in newest}
    if has_keep:
        allowed |= in_use

    for _is_keep, _mtime, _name, path in entries:
        norm = os.path.normcase(os.path.abspath(path))
        if norm in allowed:
            continue
        try:
            os.remove(path)
        except OSError:
            pass
