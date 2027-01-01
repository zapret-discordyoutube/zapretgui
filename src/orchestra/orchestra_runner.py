# orchestra/orchestra_runner.py
"""
Оркестратор: запуск winws2 со встроенным оркестратором (zapret2-fork, nfq2/winnative/orch_engine.c).

Движок сам решает по пакетам, сработала ли стратегия, выбирает стратегию для каждого
нового соединения, закрепляет лучшую для сайта и хранит знания в SQLite
(user/orchestra/orchestra.sqlite). Программа:
- собирает конфиг из шаблона lua/circular-config.txt и каталогов стратегий (orchestra.native_pool);
- запускает winws2 и читает события из user/orchestra/events.jsonl (orchestra.native_events);
- показывает закреплённые сайты и рейтинги из базы (orchestra.native_store);
- пишет в базу решения пользователя (закрепить, запретить), пока движок остановлен.

Подробный вывод движка (--debug) не нужен: он был каналом данных старого оркестратора.
"""

import glob
import os
import re
import shlex
import subprocess
import threading
import time
from collections import Counter, deque
from datetime import datetime
from types import SimpleNamespace
from typing import Callable, Dict, List, Optional

from log.log import log
from log.machine_pauses import PAUSES

from config.runtime_layout import APPLICATION_PATHS, ApplicationPaths
from profile.launch_validation import launch_trouble_level
from settings.mode import ENGINE_WINWS2, EXE_NAME_WINWS2
from winws_runtime.health.winws_output import relevant_error_line

from settings.store import (
    get_orchestra_heavy_direct,
    get_orchestra_keep_debug_file,
    get_orchestra_lock_successes,
    get_orchestra_unlock_fails,
    get_orchestra_whitelist_user_domains,
    set_orchestra_whitelist_user_domains,
)
from orchestra.defaults import TORRENT_APPS
from orchestra.disk_use import DiskUse
from orchestra.ignored_targets import get_orchestra_ignored_exact_domains
from orchestra.native_events import EventTail, format_event
from utils.hidden_errors import hidden_error


class _RestartBatch:
    """Перезапуск, которого ждут сразу несколько изменений (restart_soon)."""

    def __init__(self) -> None:
        self.started = time.monotonic()
        self.due = self.started
        self.changes = 0
        self.ok = False
        self.done = threading.Event()


# изменения одно за другим ждут столько после последнего щелчка и уходят в движок одним перезапуском
# Журнал только что остановленного оркестратора: поток вывода отпускает файл через доли секунды.
LOG_DELETE_ATTEMPTS = 10
LOG_DELETE_PAUSE_S = 0.2
_RESTART_JOIN_S = 1.5
_RESTART_JOIN_MAX_S = 6.0
# паузы перед повтором запуска, пока Windows убирает фильтры WinDivert прошлого запуска
_DRIVER_BUSY_PAUSES_S = (1.0, 2.0, 4.0)


def _driver_still_busy(exit_code, output) -> bool:
    from winws_runtime.runners.spawn_failure import SpawnFailureKind, classify_spawn_failure

    kind = classify_spawn_failure(int(exit_code or 0) & 0xFFFFFFFF, "\n".join(map(str, output or ()))).kind
    return kind == SpawnFailureKind.WINDIVERT_CONFLICT



# сколько ждать от Windows слов «сеанс завершается», когда движок уже закрыт: в отчётах — до секунды
_SESSION_END_WAIT_S = 1.5

# жалобы самого winws2 идут в базу отчётов (reports.issues). «desync ERROR» стоит следом за строкой с причиной и её не
# называет, «orchestra: {…}» — события, а не слова
_ENGINE_COMPLAINT = re.compile(r"(?i)^(?!orchestra: \{)(?!\(nonfatal\))(?!desync ERROR\. passing)(?=.*\b(?:error|failed|fatal|cannot|could not|unable|invalid|out of memory|no space)\b)")


def _report_engine_line(line: str) -> None:
    from reports.public import submit_engine_line

    submit_engine_line(ENGINE_WINWS2, line)


def _send_engine_report(code: int, summary: dict) -> None:
    """Автоотчёт о падении движка; при аварии (0xC…) сначала в журнал попадает запись Windows с именем модуля."""
    from winws_runtime.health.engine_crash import is_crash_code, report_engine_crash

    if is_crash_code(code):
        report_engine_crash(EXE_NAME_WINWS2, code, summary)
        return
    from reports.public import request_log_upload

    request_log_upload("engine", summary)


def _check_driver_before_start() -> None:
    """То же, что перед обычным запуском: запись драйвера от удалённой копии программы убирается сама (WinDivert, код 2,
    2026-12-22), выгружающемуся драйверу даётся время. Оркестратор запускает движок сам и раньше это обходил.

    Запуск не отменяет: если драйвер всё же занят, причину назовёт движок."""
    from winws_runtime.health.windivert_diagnostics import ensure_windivert_ready_before_spawn

    result = ensure_windivert_ready_before_spawn()
    if not result.ready:
        log(f"Оркестратор: драйвер не готов к запуску: {result.description}", "INFO")


def _driver_diagnosis(exit_code, output):
    """Разбор отказа WinDivert — тот же, что у обычного запуска; None, если дело не в драйвере."""
    text = "\n".join(map(str, output or ()))
    if "error opening filter" not in text.lower():
        return None
    from winws_runtime.health.winws_exit_diagnosis import diagnose_winws_exit

    return diagnose_winws_exit(int(exit_code or 0) & 0xFFFFFFFF, text)


def _drop_expired_fallbacks(home_path: str = "") -> None:
    """Запуск оркестратора: строки блока «Запасные адреса» проверяются сразу (orchestra.fallback_watch) — нужные
    продлеваются, ненужные уходят. Дальше то же раз в полчаса делает фоновая проверка программы."""
    _ = home_path
    from orchestra.fallback_watch import run

    run("запуск оркестратора")


from orchestra.native_store import OrchestraStore
from winws_runtime.engine.process_control import (
    LATE_EXIT_WAIT_SECONDS,
    process_is_leaving,
    stop_process,
    wait_leaving_processes,
    wait_process_exit,
)
from winws_runtime.engine.startup import (
    DEFAULT_READY_TIMEOUT_SECONDS,
    DEFAULT_SETTLE_SECONDS,
    READY_MARKER,
)

# Строка, которой winws2 сообщает, что драйвер открыт и перехват начался.
_ENGINE_READY_MARKER = READY_MARKER.decode("ascii")
_STARTUP_READY_TIMEOUT_SEC = DEFAULT_READY_TIMEOUT_SECONDS
_PROCESS_STOP_TIMEOUT_SEC = 5.0
_LATE_EXIT_WAIT_SEC = LATE_EXIT_WAIT_SECONDS  # перезапуск ждёт движок, который закрывается дольше обычного
_READER_JOIN_TIMEOUT_SEC = 2.0
# Как часто читать новые события движка
# the engine writes its events in batches every 250 ms; reading twice a second is enough
_EVENTS_POLL_SEC = 0.5

# Максимальное количество лог-файлов оркестратора
MAX_ORCHESTRA_LOGS = 10

# Сколько байт с конца лога читать для просмотра
LOG_VIEW_MAX_BYTES = 1024 * 1024

# Имя рабочего конфига (по нему диагностика узнаёт процесс оркестратора)
ORCHESTRA_RUNTIME_CONFIG_NAME = "orchestra.runtime.txt"

# Служебный белый список: то, что оркестратор не трогает никогда. Российские сайты здесь больше не перечисляются
# (владелец 2026-12-19: «хостлисты удалим старые, будут asn правильные российские»): их сети лежат в
# lists/ipset-ru-white.txt, и новый сайт там сначала пробуется без обхода (orchestra.home_networks).
DEFAULT_WHITELIST_DOMAINS = {
    # локальные адреса
    "localhost",
    "127.0.0.1",
    # Telegram Proxy работает как отдельный модуль, оркестратор не должен его обучать.
    *get_orchestra_ignored_exact_domains(),
}


def _is_default_whitelist_domain(hostname: str) -> bool:
    """Системный домен белого списка (нельзя удалить)."""
    if not hostname:
        return False
    hostname = hostname.lower().strip().rstrip('.')
    return hostname in DEFAULT_WHITELIST_DOMAINS


# Константы для скрытого запуска процесса
SW_HIDE = 0
from winws_runtime.runners.constants import ENGINE_CREATION_FLAGS  # no console, no conhost (owner 2026-12-18)
from winws_runtime.runners.engine_spawn import spawn_engine
STARTF_USESHOWWINDOW = 0x00000001


# сколько после «syn_broken» молчание того же адреса считается делом стратегии, а не закрытым адресом
SYN_BROKEN_HOLD_S = 120.0
# the same success (site, strategy, program) is written to the log once per this many seconds (_repeat_success)
REPEAT_SUCCESS_QUIET_S = 600.0


class OrchestraRunner:
    """Запуск и остановка winws2 со встроенным оркестратором, события, знания."""

    def __init__(self, zapret_path: str = None):
        paths = APPLICATION_PATHS if zapret_path is None else ApplicationPaths.from_root(zapret_path)
        self.paths = paths
        self.zapret_path = str(paths.root)
        self.winws_exe = str(paths.exe_dir / EXE_NAME_WINWS2)
        self.lua_path = str(paths.lua_dir)
        self.logs_path = str(paths.logs_dir)
        self.user_lua_path = str(paths.user_lua_dir)

        # Шаблон поставки (только читается): профили, фильтры, фейки. Стратегии берутся из каталогов.
        self.config_path = os.path.join(self.lua_path, "circular-config.txt")
        self.runtime_config_path = os.path.join(self.user_lua_path, ORCHESTRA_RUNTIME_CONFIG_NAME)
        # Белый список (exclude hostlist); путь user/lua/whitelist.txt прописан в шаблоне
        self.whitelist_path = os.path.join(self.user_lua_path, "whitelist.txt")

        # Своя папка знаний: движок в песочнице получает к ней право записи вместе со всем,
        # что в ней лежит, поэтому там нет ничего, кроме файлов оркестратора.
        self.data_path = str(paths.user_dir / "orchestra")
        self.db_path = os.path.join(self.data_path, "orchestra.sqlite")
        self.events_path = os.path.join(self.data_path, "events.jsonl")
        self.skip_pass_path = os.path.join(self.data_path, "skip-pass.txt")
        self.store = OrchestraStore(self.db_path)

        self.current_log_id: Optional[str] = None
        self.debug_log_path: Optional[str] = None
        self.keep_debug_file = bool(get_orchestra_keep_debug_file())

        # Состояние
        self.running_process: Optional[subprocess.Popen] = None
        self.output_thread: Optional[threading.Thread] = None
        self.events_thread: Optional[threading.Thread] = None
        self.stop_event = threading.Event()
        self._startup_signal = threading.Event()
        self._startup_ready = False
        self._log_lock = threading.Lock()
        self._pending_changes: list[Callable[[], None]] = []
        self._pending_lock = threading.Lock()
        # запуск, остановка и перезапуск идут по одному (см. restart_soon)
        self._lifecycle = threading.RLock()
        self._stops_waiting = 0
        self._join_lock = threading.Lock()
        self._restart_batch: Optional[_RestartBatch] = None
        # Живая история событий для страниц: (номер, событие). Страница забирает новые по номеру,
        # поэтому видит и то, что было до её открытия, и ничего не теряет между опросами.
        self._events: deque = deque(maxlen=2000)
        self._event_seq = 0
        self._events_lock = threading.Lock()
        # адреса, где соединение сломала стратегия с данными в SYN (событие движка «syn_broken»): «адрес не отвечает»
        # от наблюдения за таблицей соединений для них ложный (владелец 2026-12-19: toldot.com, ru.wikipedia.org
        # получили «запасной адрес», хотя их адреса открыты)
        self._syn_broken_at: dict[str, float] = {}
        self.session_counts: Dict[str, int] = {}
        self.session_started_at: float = 0.0
        self.last_event_at: float = 0.0

        # Стратегии пулов последней сборки: {askey: [(id, название)]}
        self._pool_titles: Dict[str, List[tuple[str, str]]] = {}
        self._entries: Dict[str, object] = {}
        self._pools: Dict[str, tuple] = {}
        self._families: Optional[Dict[str, str]] = None
        self.last_config_problems: list = []

        # Белый список (exclude list) - домены которые НЕ обрабатываются
        self.user_whitelist: list = []
        self.whitelist: set = set()
        # следующий запуск сменяет движок, который ещё работает (после обновления): см. preset_launch_service
        self.handoff: bool = False

        # Callbacks
        self.output_callback: Optional[Callable[[str], None]] = None
        self.lock_callback: Optional[Callable[[str, str], None]] = None
        self.unlock_callback: Optional[Callable[[str], None]] = None

        # Диагностика старта/быстрого падения процесса
        self.last_start_error: str = ""
        self.last_exit_info: Optional[dict] = None
        self.last_start_attempt_ts: float = 0.0
        self._recent_output_lines = deque(maxlen=60)
        self.last_launch_config_path: str = ""
        self.last_launch_command: List[str] = []
        self._startup_forwarded_signatures = deque(maxlen=80)

    def _remember_output_line(self, line: str):
        """Запоминает последние строки stdout для диагностики падений."""
        text = (line or "").strip()
        if not text:
            return
        if self._recent_output_lines and "unknown option -- " in self._recent_output_lines[-1]:
            return  # дальше идёт вся справка движка, больше сотни строк: она вытесняла саму причину
        self._recent_output_lines.append(text)

    def _get_recent_output_tail(self, max_lines: int = 8) -> list:
        """Возвращает последние строки вывода winws2 для диагностики."""
        if max_lines <= 0:
            return []
        lines = list(self._recent_output_lines)
        if not lines:
            return []
        return lines[-max_lines:]

    def _looks_like_error_output_line(self, line: str) -> bool:
        """Определяет, похожа ли сырая строка winws2 на ошибку запуска."""
        text = str(line or "").strip().lower()
        if not text:
            return False

        markers = (
            "error",
            "fatal",
            "failed",
            "invalid",
            "cannot",
            "can't",
            "access denied",
            "permission",
            "not found",
            "unknown option",
            "winerror",
            "exception",
            "ошиб",
            "не удалось",
            "не найден",
            "некоррект",
        )
        return any(marker in text for marker in markers)

    def _is_startup_phase(self, window_sec: float = 12.0) -> bool:
        """Возвращает True в течение первых window_sec секунд после запуска."""
        if self.last_start_attempt_ts <= 0:
            return False
        return (time.monotonic() - self.last_start_attempt_ts) <= window_sec

    def _get_config_preview_lines(self, config_path: str, max_lines: int = 6) -> list:
        """Возвращает короткий preview активного конфига запуска."""
        path = str(config_path or "").strip()
        if not path or max_lines <= 0:
            return []

        if not os.path.exists(path):
            return [f"Конфиг не найден: {path}"]

        preview = []
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for index, raw in enumerate(fh, start=1):
                    line = str(raw or "").strip()
                    if not line or line.startswith("#") or line.startswith(";"):
                        continue

                    if len(line) > 220:
                        line = line[:220] + " ..."

                    preview.append(f"  L{index}: {line}")
                    if len(preview) >= max_lines:
                        break
        except Exception as e:
            return [f"Не удалось прочитать конфиг: {e}"]

        return preview

    def _build_startup_diagnostics(self, exit_code: Optional[int], uptime_sec: float) -> list:
        """Собирает подробные диагностические строки по падению старта."""
        lines = []

        if exit_code is not None:
            lines.append(f"{ENGINE_WINWS2} завершился с кодом {exit_code} через {uptime_sec:.1f}с")

        if exit_code == 87:
            lines.append("Код 87 (ERROR_INVALID_PARAMETER): вероятна ошибка параметра в конфиге или командной строке")

        if self.last_launch_config_path:
            lines.append(f"Конфиг запуска: {self.last_launch_config_path}")
            preview = self._get_config_preview_lines(self.last_launch_config_path, 6)
            if preview:
                lines.append("Фрагмент конфига:")
                lines.extend(preview)

        if self.last_launch_command:
            cmd_preview = " ".join(self.last_launch_command)
            if len(cmd_preview) > 500:
                cmd_preview = cmd_preview[:500] + " ..."
            lines.append(f"Команда: {cmd_preview}")

        lines.append(f"Рабочая папка: {self.zapret_path}")

        tail = self._get_recent_output_tail(8)
        if tail:
            lines.append(f"Последние строки {ENGINE_WINWS2}:")
            for line in tail:
                clean = str(line).strip()
                if len(clean) > 300:
                    clean = clean[:300] + " ..."
                lines.append(f"  • {clean}")
        else:
            lines.append(f"{ENGINE_WINWS2} не успел вывести диагностические строки в stdout")

        if self.current_log_id:
            lines.append(f"Лог сессии: orchestra_{self.current_log_id}.log")

        return lines

    def _emit_startup_diagnostics(self, lines: list):
        """Пишет расширенную диагностику старта в лог и в callback UI."""
        if not lines:
            return

        for line in lines:
            if not line:
                continue
            log(f"[startup-diagnostics] {line}", "INFO")
            if self.output_callback:
                self.output_callback(f"[INFO] {line}")

    def _forward_startup_raw_output(self, timestamp: str, line: str):
        """Прокидывает важные сырые строки winws2 в UI во время старта."""
        text = str(line or "").strip()
        if not text:
            return

        signature = " ".join(text.lower().split())
        if signature in self._startup_forwarded_signatures:
            return

        self._startup_forwarded_signatures.append(signature)
        msg = f"[{timestamp}] [WINWS2] {text}"
        log(f"[{ENGINE_WINWS2} startup] {text}", "INFO")
        if self.output_callback:
            self.output_callback(msg)

    def _reset_foreign_driver(self, exit_code: Optional[int]) -> bool:
        """Движку помешала служба драйвера от другой копии программы: она убирается, запуск повторяется сам."""
        try:
            diagnosis = _driver_diagnosis(exit_code, self._recent_output_lines)
            if diagnosis is None or diagnosis.auto_fix != "reset_driver_service":
                return False
            from winws_runtime.health.windivert_auto_fix import execute_windivert_auto_fix

            ok, message = execute_windivert_auto_fix("reset_driver_service")
        except Exception as e:
            log(f"Оркестратор: служба драйвера не исправлена: {e}", "WARNING")
            return False
        if ok:
            self._retry_note = "Служба драйвера от другой копии программы убрана"
        log(f"Оркестратор: {diagnosis.cause}. {message}", "INFO" if ok else "WARNING")
        return bool(ok)

    def _log_driver_facts(self) -> None:
        if not any("windivert" in str(line).lower() for line in self._recent_output_lines):
            return
        try:
            from winws_runtime.health.windivert_diagnostics import driver_facts_line

            log(driver_facts_line(), "INFO")
        except Exception as e:
            log(f"Факты о драйвере собрать не удалось: {e}", "DEBUG")

    def _guess_start_failure_reason(self, exit_code: Optional[int] = None) -> str:
        """Пытается определить вероятную причину быстрого завершения процесса."""
        tail = "\n".join(self._recent_output_lines).lower()

        try:
            diagnosis = _driver_diagnosis(exit_code, self._recent_output_lines)
        except Exception:
            hidden_error()
            diagnosis = None
        if diagnosis is not None:
            return f"{diagnosis.cause.rstrip('.')}. Что сделать: {diagnosis.solution.rstrip('.')}"

        # до проверки слов: при незнакомом параметре winws2 печатает всю справку, в ней есть и «WINDIVERT FILTER», и человек
        # читал «ошибка WinDivert (драйвер/доступ/занято)» (отчёт 29.12.2026: в шаблон вписали --wf-forward=1)
        unknown = re.search(r"unknown option -- (\S+)", "\n".join(self._recent_output_lines))
        if unknown:
            return (f"движок не знает параметр «--{unknown.group(1)}» из своих настроек. Если его вписали вручную в "
                    "lua/circular-config.txt, уберите; если нет — установите программу заново")

        if exit_code == 87:
            return f"некорректный параметр запуска (проверьте конфиг и параметры {ENGINE_WINWS2})"

        checks = (
            # раньше Lua: в строке «A copy of winws2 is already running» нет слова lua, а вывод выше его есть
            # («LUA v5.1»), и причина читалась как «ошибка Lua-скрипта» (22.0.1.7 у владельца 2026-12-19)
            (("already running with the same filter",), f"уже работает другой {ENGINE_WINWS2} с тем же фильтром (прежний движок не остановлен)"),
            (("windivert", "filter driver", "wd_filter"), "ошибка WinDivert (драйвер/доступ/занято)"),
            (("access is denied", "permission denied", "denied"), "недостаточно прав (запуск без администратора)"),
            (("no such file", "not found", "cannot open", "failed to open"), "не найден файл из конфигурации (lua/bin/lists)"),
            (("unknown option", "invalid option", "bad option", "invalid argument", "error_invalid_parameter"), "некорректный параметр в конфиге/команде"),
            # «lua» без двоеточия было и в пути «…/user/lua/whitelist.txt» строкой загрузки списка
            (("lua error", ".lua:", "syntax error", "runtime error", "stack traceback"), "ошибка Lua-скрипта"),
        )

        for tokens, reason in checks:
            if any(token in tail for token in tokens):
                return reason

        from winws_runtime.health.post_mortem import closed_at_start_message

        closed = closed_at_start_message(exit_code, "\n".join(self._recent_output_lines))
        if closed:
            return closed
        said = relevant_error_line("\n".join(self._recent_output_lines), fallback="none")
        if exit_code is not None and said:
            return f"движок сообщил: {said[:200]} (код {exit_code})"
        if exit_code == 0:
            return "процесс завершился сразу после старта"
        if exit_code is not None:
            return f"процесс завершился с кодом {exit_code}"
        return "процесс завершился сразу после запуска"

    def set_keep_debug_file(self, keep: bool):
        """Писать ли подробный лог движка (для техподдержки) при следующем запуске."""
        self.keep_debug_file = bool(keep)

    def set_output_callback(self, callback: Callable[[str], None]):
        """Callback для получения строк лога"""
        self.output_callback = callback

    def set_lock_callback(self, callback: Callable[[str, str], None]):
        """Callback при закреплении стратегии (hostname, strategy_id)"""
        self.lock_callback = callback

    def set_unlock_callback(self, callback: Callable[[str], None]):
        """Callback при снятии закрепления (hostname)"""
        self.unlock_callback = callback

    def _emit(self, text: str) -> None:
        self._write_session_log(text)
        callback = self.output_callback
        if callback:
            try:
                callback(text)
            except Exception as e:
                log(f"Ошибка callback оркестратора: {e}", "DEBUG")

    def _write_session_log(self, text: str) -> None:
        # one open handle per session log, flushed by the events thread every half second and at stop
        # (an open, append and close for every line cost a disk operation per event)
        path = self.debug_log_path
        if not path:
            return
        with self._log_lock:
            try:
                handle = getattr(self, "_log_handle", None)
                if handle is None or getattr(self, "_log_handle_path", "") != path:
                    if handle is not None:
                        handle.close()
                    handle = open(path, "a", encoding="utf-8")
                    self._log_handle, self._log_handle_path = handle, path
                handle.write(text.rstrip("\n") + "\n")
            except OSError:
                self._log_handle = None

    def _flush_session_log(self, *, close: bool = False) -> None:
        with self._log_lock:
            handle = getattr(self, "_log_handle", None)
            if handle is None:
                return
            try:
                handle.flush()
                if close:
                    handle.close()
                    self._log_handle = None
            except OSError:
                self._log_handle = None

    def _release_session_log(self) -> None:
        """The last lines after a stop («Оркестратор остановлен») opened the file again and nobody closed it: the journal could
        not be deleted until the program was closed (auto reports 22.0.1.104-.115)."""
        if not self.is_running():
            self._flush_session_log(close=True)

    # ==================== LOG ROTATION METHODS ====================

    def _generate_log_id(self) -> str:
        """
        Генерирует уникальный ID для лог-файла.
        Формат: YYYYMMDD_HHMMSS (только timestamp для читаемости)
        """
        return datetime.now().strftime("%Y%m%d_%H%M%S")

    def _generate_log_path(self, log_id: str) -> str:
        """Генерирует путь к лог-файлу по ID"""
        return os.path.join(self.logs_path, f"orchestra_{log_id}.log")

    def _get_all_orchestra_logs(self) -> List[dict]:
        """
        Возвращает список всех лог-файлов оркестратора.

        Returns:
            Список словарей с информацией о логах, отсортированный по дате (новые первые):
            [{'id': str, 'path': str, 'size': int, 'created': datetime, 'filename': str}, ...]
        """
        logs = []
        pattern = os.path.join(self.logs_path, "orchestra_*.log")

        for filepath in glob.glob(pattern):
            try:
                filename = os.path.basename(filepath)
                # Извлекаем ID из имени файла (orchestra_YYYYMMDD_HHMMSS_XXXX.log)
                log_id = filename.replace("orchestra_", "").replace(".log", "")

                stat = os.stat(filepath)

                # Парсим дату из ID (YYYYMMDD_HHMMSS)
                try:
                    created = datetime.strptime(log_id, "%Y%m%d_%H%M%S")
                except ValueError:
                    created = datetime.fromtimestamp(stat.st_mtime)

                logs.append({
                    'id': log_id,
                    'path': filepath,
                    'filename': filename,
                    'size': stat.st_size,
                    'created': created
                })
            except Exception as e:
                log(f"Ошибка чтения лог-файла {filepath}: {e}", "DEBUG")

        # Сортируем по дате создания (новые первые)
        logs.sort(key=lambda x: x['created'], reverse=True)
        return logs

    def _cleanup_old_logs(self) -> int:
        """
        Удаляет старые лог-файлы, оставляя только MAX_ORCHESTRA_LOGS штук.

        Returns:
            Количество удалённых файлов
        """
        logs = self._get_all_orchestra_logs()
        deleted = 0

        if len(logs) > MAX_ORCHESTRA_LOGS:
            # Удаляем самые старые (они в конце списка)
            logs_to_delete = logs[MAX_ORCHESTRA_LOGS:]

            for log_info in logs_to_delete:
                try:
                    os.remove(log_info['path'])
                    deleted += 1
                    log(f"Удалён старый лог: {log_info['filename']}", "DEBUG")
                except Exception as e:
                    log(f"Ошибка удаления лога {log_info['filename']}: {e}", "DEBUG")

        if deleted:
            log(f"Ротация логов оркестратора: удалено {deleted} файлов", "INFO")

        return deleted

    def get_log_history(self) -> List[dict]:
        """
        Возвращает историю логов для UI.

        Returns:
            Список словарей с информацией о логах (без полного пути)
        """
        logs = self._get_all_orchestra_logs()
        return [{
            'id': l['id'],
            'filename': l['filename'],
            'size': l['size'],
            'size_str': self._format_size(l['size']),
            'created': l['created'].strftime("%Y-%m-%d %H:%M:%S"),
            'is_current': l['id'] == self.current_log_id
        } for l in logs]

    def _format_size(self, size: int) -> str:
        """Форматирует размер файла в человекочитаемый вид"""
        if size < 1024:
            return f"{size} B"
        elif size < 1024 * 1024:
            return f"{size / 1024:.1f} KB"
        else:
            return f"{size / (1024 * 1024):.1f} MB"

    def get_log_content(self, log_id: str, max_bytes: int = LOG_VIEW_MAX_BYTES) -> Optional[str]:
        """
        Возвращает конец лог-файла по ID (не больше max_bytes).

        Args:
            log_id: ID лога
            max_bytes: сколько байт читать с конца файла

        Returns:
            Содержимое файла или None
        """
        log_path = self._generate_log_path(log_id)
        if not os.path.exists(log_path):
            return None

        try:
            with open(log_path, 'rb') as f:
                size = os.fstat(f.fileno()).st_size
                start = max(0, size - max(0, int(max_bytes)))
                f.seek(start)
                data = f.read()
            if start:
                # Первая строка обрезана посередине — отбрасываем её.
                newline = data.find(b"\n")
                data = data[newline + 1:] if newline >= 0 else b""
            return data.decode('utf-8', errors='replace')
        except Exception as e:
            log(f"Ошибка чтения лога {log_id}: {e}", "DEBUG")
            return None

    def delete_log(self, log_id: str) -> bool:
        """
        Удаляет лог-файл по ID.

        Args:
            log_id: ID лога

        Returns:
            True если удаление успешно
        """
        # Нельзя удалить текущий активный лог
        if log_id == self.current_log_id and self.is_running():
            log(f"Нельзя удалить активный лог: {log_id}", "INFO")
            return False

        log_path = self._generate_log_path(log_id)
        if not os.path.exists(log_path):
            return False
        self._release_session_log()

        for attempt in range(LOG_DELETE_ATTEMPTS):
            try:
                os.remove(log_path)
                log(f"Удалён лог: orchestra_{log_id}.log", "INFO")
                return True
            except PermissionError as e:
                # сразу после «Остановить» поток вывода ещё дописывает последние строки и держит файл
                if attempt + 1 == LOG_DELETE_ATTEMPTS:
                    log(f"Ошибка удаления лога {log_id}: {e}", "ERROR")
                    return False
                time.sleep(LOG_DELETE_PAUSE_S)
            except OSError as e:
                log(f"Ошибка удаления лога {log_id}: {e}", "ERROR")
                return False
        return False

    def clear_all_logs(self) -> int:
        """
        Удаляет все лог-файлы оркестратора (кроме текущего активного).

        Returns:
            Количество удалённых файлов
        """
        logs = self._get_all_orchestra_logs()
        deleted = 0
        self._release_session_log()

        for log_info in logs:
            # Пропускаем текущий активный лог
            if log_info['id'] == self.current_log_id and self.is_running():
                continue

            try:
                os.remove(log_info['path'])
                deleted += 1
            except Exception:
                hidden_error()

        if deleted:
            log(f"Удалено {deleted} лог-файлов оркестратора", "INFO")

        return deleted

    def _create_startup_info(self):
        """Создает STARTUPINFO для скрытого запуска"""
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags = STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = SW_HIDE
        return startupinfo

    # ==================== CONFIG ====================

    def _load_catalogs(self):
        from pathlib import Path

        from core.paths import AppPaths
        from profile.strategy_catalog import load_strategy_catalogs

        # the catalogs lie next to the program : <local root>/system/strategy_catalogs
        local_root = Path(self.paths.strategy_catalogs_dir).parent.parent
        return load_strategy_catalogs(AppPaths(user_root=Path(self.paths.user_data_root), local_root=local_root), "winws2")

    def _load_fakes(self):
        from fakes.catalog_repository import read_fakes_catalog

        return read_fakes_catalog(self.paths.fakes_catalog_database)

    def _write_skip_pass_file(self) -> str:
        """Sites of known blocked services, from the program's lists: there pass (no bypass) is tried last."""
        from orchestra.defaults import KNOWN_BLOCKED_LISTS

        domains: set[str] = set()
        lists_dir = getattr(self.paths, "lists_dir", None)
        for name in KNOWN_BLOCKED_LISTS:
            path = os.path.join(str(lists_dir), name) if lists_dir else ""
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    for raw in f:
                        line = raw.split("#", 1)[0].strip().lower()
                        if line and "/" not in line and ":" not in line and "." in line:
                            domains.add(line)
            except OSError:
                continue
        os.makedirs(self.data_path, exist_ok=True)
        with open(self.skip_pass_path, "w", encoding="utf-8", newline="\n") as f:
            for domain in sorted(domains):
                f.write(domain + "\n")
        return self.skip_pass_path

    def _drop_legacy_pass_bans(self) -> None:
        """Before 22.0.0.13 the engine saved the built-in "never pass" list as the user's own bans."""
        from orchestra.defaults import DEFAULT_BLOCKED_PASS_DOMAINS, PASS_STRATEGY

        try:
            self.store.drop_user_blocks(PASS_STRATEGY, sorted(DEFAULT_BLOCKED_PASS_DOMAINS))
        except Exception as e:
            log(f"Оркестратор: не удалось убрать старые запреты pass: {e}", "DEBUG")

    def build_config(self, *, write_files: bool = True):
        """Собирает конфиг движка из шаблона и каталогов. Возвращает NativeConfig."""
        from orchestra.native_pool import build_native_config

        with open(self.config_path, "r", encoding="utf-8", errors="replace") as f:
            template = f.read()
        catalogs = self._load_catalogs()
        extra = {
            # a site = its registrable domain (youtube.com, not www.youtube.com; bbc.co.uk stays whole)
            "nld": "2",
            "lock_successes": str(int(get_orchestra_lock_successes())),
            "unlock_fails": str(int(get_orchestra_unlock_fails())),
            # проверки самой программы (посредники hosts, запасные адреса) идут через обход, но не учат
            # оркестратор и не пишутся в журнал: 103 из 172 неудач в журнале владельца 2026-12-19 были пробами
            # мёртвых посредников, и стратегии amd.com, brave.com… «не работали» из-за посредника
            "quiet_apps": "zapret.exe",
            # участники раздач без обхода (владелец 2026-12-22: «пускай торренты без обхода»); трекеры по имени — с обходом
            "torrent_apps": "+".join(TORRENT_APPS),
        }
        # сети российских сервисов (lists/ipset-ru-white.txt, обновляется при каждой сборке): новый сайт там сначала
        # пробуется без обхода (владелец 2026-12-19: rutube.ru, rambler.ru получали ненужные им стратегии и ломались)
        # путь передаётся всегда: обновление может положить файл на миг позже запуска движка, и движок
        # перечитывает его сам, пока список пуст (владелец 2026-12-19: российские сайты шли через обход)
        extra["home_ipset"] = str(self.paths.shipped_lists_dir / "ipset-ru-white.txt")
        # адреса, которые проба признала закрытыми по IP: движок не перебирает на них стратегии (orchestra.closed_addresses)
        extra["closed_ips"] = self._closed_ips_path()
        # общие подсказки сервера отчётов (reports.hints): для нового сайта сначала то, что работает у людей того же
        # провайдера — для сайта, подсети его сервера и вида соединения; движок перечитывает файл сам
        from reports.hints import engine_hints_path

        extra["hints"] = engine_hints_path(getattr(self, "data_path", "") or ".")
        if write_files:
            extra["skip_pass"] = self._write_skip_pass_file()
            if not getattr(self, "_legacy_pass_dropped", False):
                self._legacy_pass_dropped = True
                self._drop_legacy_pass_bans()
        config = build_native_config(
            template,
            catalogs,
            self._load_fakes,
            events=self.events_path if write_files else "",
            db=self.db_path if write_files else "",
            extra_args=extra,
            program_rule=self._program_rule(),
        )
        titles: Dict[str, List[tuple[str, str]]] = {}
        names = {}
        for catalog in catalogs.values():
            for entry in catalog.values():
                names.setdefault(entry.strategy_id, str(getattr(entry, "name", "") or entry.strategy_id))
        for key, pool in config.pools.items():
            titles[key] = [(s.strategy_id, names.get(s.strategy_id, s.strategy_id)) for s in pool]
        self._pool_titles = titles
        self._entries = {entry.strategy_id: entry for catalog in catalogs.values() for entry in catalog.values()}
        self._pools = config.pools
        self._families = None
        self.last_config_problems = list(config.problems())
        return config

    @staticmethod
    def _program_rule() -> tuple[str, tuple[str, ...]]:
        """Which programs the orchestrator handles (Настройки оркестратора -> «Программы»)."""
        try:
            from settings.store import get_orchestra_settings

            values = get_orchestra_settings() or {}
            return str(values.get("programs_mode") or "off"), tuple(values.get("programs") or ())
        except Exception as e:
            log(f"Оркестратор: не удалось прочитать правило программ: {e}", "WARNING")
            return "off", ()

    def pool_strategies(self, askey: str) -> List[tuple[str, str]]:
        """Стратегии пула для выбора в интерфейсе: [(id, название)] в порядке пула."""
        if not self._pool_titles:
            try:
                self.build_config(write_files=False)
            except Exception as e:
                log(f"Не удалось собрать пул оркестратора: {e}", "WARNING")
                return []
        return list(self._pool_titles.get(askey, []))

    def strategy_title(self, askey: str, strategy_id: str) -> str:
        for sid, title in self.pool_strategies(askey):
            if sid == strategy_id:
                return title
        return strategy_id

    def strategy_family(self, strategy_id: str) -> str:
        """Способ обхода стратегии (подмена, разделение…) для значка на странице запретов: ключ profile.strategy_families.

        Считается при первом вопросе, а не при каждом запуске движка."""
        if self._families is None:
            from profile.strategy_families import strategy_family_key_for_entry, strategy_family_keys

            families = strategy_family_keys(self._entries)
            # стратегии без каталога (UDP: fake-quic_google-all_1e58) описаны только своими строками
            for pool in self._pools.values():
                for strategy in pool:
                    if strategy.strategy_id not in families:
                        args = "\n".join(f"--lua-desync={value}" for value in strategy.desyncs)
                        families[strategy.strategy_id] = strategy_family_key_for_entry(SimpleNamespace(args=args))
            self._families = families
        return self._families.get(strategy_id, "other")

    def _write_runtime_config(self) -> str:
        config = self.build_config()
        for problem in self.last_config_problems:
            log(f"Оркестратор: стратегия {problem.strategy_id} ({problem.pool}) не вошла в пул: {problem.reason}", "WARNING")
        text = config.text
        redirect_part = self._redirect_filter_line()
        if redirect_part:
            # подмена закрытых адресов (orchestra.address_redirect): фильтр берёт оба адреса целиком; общий ключ
            # движка, поэтому строка идёт первой, до профилей
            text = redirect_part + "\n" + text
        if getattr(self, "handoff", False):
            # прежний движок ещё работает с тем же фильтром: без этого новый откажется стартовать рядом
            text = text.rstrip("\n") + "\n--wf-dup-check=0\n"
        if self.keep_debug_file and self.current_log_id:
            debug_path = os.path.join(self.logs_path, f"winws2_debug_{self.current_log_id}.log").replace("\\", "/")
            text = shlex.quote(f"--debug=@{debug_path}") + "\n" + text
        os.makedirs(self.user_lua_path, exist_ok=True)
        with open(self.runtime_config_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return self.runtime_config_path

    def prepare(self) -> bool:
        """Проверяет наличие всех необходимых файлов."""
        if not os.path.exists(self.winws_exe):
            log(f"{EXE_NAME_WINWS2} не найден: {self.winws_exe}", "ERROR")
            return False
        if not os.path.exists(self.config_path):
            log(f"Конфиг не найден: {self.config_path}", "ERROR")
            return False
        try:
            from orchestra.native_migration import migrate_old_settings

            migrate_old_settings(self)
        except Exception as e:
            log(f"Перенос старых знаний оркестратора не удался: {e}", "WARNING")
        self._generate_whitelist_file()
        log("Оркестратор готов к запуску", "INFO")
        return True

    # ==================== USER CHANGES ====================

    def apply_user_change(self, change: Callable[[], None]) -> bool:
        """Решение пользователя пишется в базу, пока движок остановлен.

        Запущенный движок держит знания в памяти и при остановке сохраняет их поверх.
        Поэтому при работающем движке изменение ждёт ближайшей остановки
        (restart_soon()), а без движка пишется сразу. True — движок работает, нужен перезапуск.
        """
        # под общим замком: между остановкой и запуском внутри перезапуска движка нет, а база уже занята
        with self._lifecycle:
            if self.is_running():
                with self._pending_lock:
                    self._pending_changes.append(change)
                return True
            change()
            return False

    def restart_soon(self) -> bool:
        """Перезапуск после изменения в интерфейсе; изменения одно за другим ждут друг друга и идут одним перезапуском.

        Человек запрещает стратегии строка за строкой, и раньше каждый щелчок перезапускал движок сам: 40 запусков за
        6 минут посреди звонка, а два перезапуска разом дали три красных ошибки, из них «ошибка WinDivert», которой не
        было (ZAP-0488 2026-12-22). Возвращается, когда движок уже работает с изменением; False — он остановлен.
        """
        with self._join_lock:
            batch = self._restart_batch
            leader = batch is None
            if batch is None:
                batch = self._restart_batch = _RestartBatch()
            batch.changes += 1
            batch.due = min(time.monotonic() + _RESTART_JOIN_S, batch.started + _RESTART_JOIN_MAX_S)
        if not leader:
            batch.done.wait(60)
            return batch.ok
        try:
            while True:
                with self._join_lock:
                    left = batch.due - time.monotonic()
                    if left <= 0:
                        self._restart_batch = None
                        break
                time.sleep(left)
            with self._lifecycle:
                if self.is_running() and not getattr(self, "_stopping", False):
                    if batch.changes > 1:
                        log(f"Изменений подряд: {batch.changes} — один перезапуск на все", "INFO")
                    batch.ok = self.restart()
        finally:
            with self._join_lock:
                if self._restart_batch is batch:
                    self._restart_batch = None
            batch.done.set()
        return batch.ok

    def _apply_pending_changes(self) -> None:
        with self._pending_lock:
            changes, self._pending_changes = self._pending_changes, []
        for change in changes:
            try:
                change()
            except Exception as e:
                log(f"Не удалось сохранить изменение оркестратора: {e}", "ERROR")

    # ==================== RUN ====================

    def start(self) -> bool:
        """Запускает оркестратор. True если запуск успешен.

        Windows может не принять фильтры WinDivert, и движок закрывается с кодом 0x8032000A или 0x80320009 — запуск
        повторяется сам. По отчётам 2026-12-22 при 0x8032000A повторы не помогали ни разу: причина держится минутами,
        чаще всего рядом с защитой игр (winws_runtime.health.game_protection).
        """
        with self._lifecycle:
            for number, pause in enumerate((*_DRIVER_BUSY_PAUSES_S, None), start=1):
                self._driver_busy = False
                self._retry_note = ""
                self._may_retry_start = pause is not None
                if self._start():
                    if number > 1:
                        log(f"Оркестратор запустился с попытки {number}", "INFO")
                    return True
                if not self._driver_busy or pause is None:
                    return False
                note = self._retry_note or "Windows не приняла фильтры обхода"
                log(f"{note} — повтор запуска через {pause:g} с", "INFO")
                until = time.monotonic() + pause
                while time.monotonic() < until:
                    if self._stopping or self._stops_waiting:
                        log("Повтор запуска отменён: оркестратор останавливают", "INFO")
                        return False
                    time.sleep(0.1)
            return False

    def _start(self) -> bool:
        if self.is_running():
            log("Оркестратор уже запущен", "WARNING")
            return False

        if not self.prepare():
            self.last_start_error = "Оркестратор не готов к запуску (проверьте lua/exe/config файлы)"
            return False

        self.last_start_error = ""
        self.last_exit_info = None
        self._stopping = False
        self._recent_output_lines.clear()
        self.last_start_attempt_ts = 0.0
        self.last_launch_config_path = ""
        self.last_launch_command = []
        self._startup_forwarded_signatures.clear()
        # движок мог закрыться сам, а чтение его событий — остаться: два чтения дают двойные строки журнала
        self._stop_readers()

        self._apply_pending_changes()
        # fallback addresses of sites whose address the provider closed live a day (orchestra.address_fallback)
        threading.Thread(target=_drop_expired_fallbacks, args=(str(self.paths.shipped_lists_dir / "ipset-ru-white.txt"),),
                         name="address-fallback-expiry", daemon=True).start()
        # адреса, закрытые в прошлом запуске, перепроверяются с первых минут
        self._watch_closed()

        self.current_log_id = self._generate_log_id()
        self.debug_log_path = self._generate_log_path(self.current_log_id)
        self._cleanup_old_logs()

        # своё событие у каждого запуска: чтение прошлого запуска, застрявшее на занятом диске дольше ожидания, после clear()
        # не узнало бы об остановке, и каждая строка журнала писалась бы дважды
        self.stop_event = threading.Event()
        self._startup_signal = threading.Event()
        self._startup_ready = False
        with self._events_lock:
            self.session_counts = {}
            self.last_dpi_change_at = self.last_unlock_at = 0.0
            self.vpn_tunnels = {}
            self.provider_page = ""
            self.__dict__.pop("_provider", None)
            self.__dict__.pop("_session_stats", None)
            self.session_started_at = time.time()
            self.last_event_at = 0.0

        try:
            launch_config_path = self._write_runtime_config()
        except Exception as e:
            self.last_start_error = f"Не удалось подготовить рабочий конфиг оркестратора: {e}"
            log(self.last_start_error, "ERROR")
            return False

        # события пишутся с начала: старые прочитаны в прошлой сессии
        try:
            os.makedirs(self.data_path, exist_ok=True)
            open(self.events_path, "wb").close()
        except OSError as e:
            log(f"Не удалось очистить файл событий оркестратора: {e}", "WARNING")

        try:
            cmd = [self.winws_exe, f"@{launch_config_path}"]
            total_locked = sum(len(v) for v in self.store.locks().values())
            log_msg = f"Запуск: {EXE_NAME_WINWS2} @{os.path.basename(launch_config_path)}"
            if total_locked:
                log_msg += f" (закреплено сайтов: {total_locked})"
            log(log_msg, "INFO")

            self.last_launch_config_path = launch_config_path
            self.last_launch_command = list(cmd)
            self.last_start_attempt_ts = time.monotonic()

            _check_driver_before_start()  # и метки времени TCP: стратегии с tcp_ts без них ломают соединения
            self.running_process = spawn_engine(
                cmd,
                cwd=self.zapret_path,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                startupinfo=self._create_startup_info(),
                creationflags=ENGINE_CREATION_FLAGS,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=self._engine_env(),
            )

            self.output_thread = threading.Thread(target=self._read_output, daemon=True)
            self.output_thread.start()
            self.events_thread = threading.Thread(target=self._read_events, daemon=True)
            self.events_thread.start()
            threading.Thread(target=self._write_network_card, name="orchestra-network-card", daemon=True).start()
            self._start_unanswered_watch(self.running_process)

            signaled = self._startup_signal.wait(_STARTUP_READY_TIMEOUT_SEC)
            if self._startup_ready:
                exited = wait_process_exit(self.running_process, DEFAULT_SETTLE_SECONDS)
            else:
                exited = wait_process_exit(
                    self.running_process,
                    _PROCESS_STOP_TIMEOUT_SEC if signaled else 0.0,
                )

            if exited:
                exit_code = self.running_process.poll()
                if exit_code is None:
                    exit_code = -1
                uptime_sec = max(0.0, time.monotonic() - self.last_start_attempt_ts)
                if self._stopping:
                    # «Стоп» нажали, пока движок поднимался: это не ошибка запуска, причину искать не в чем
                    log(f"Оркестратор остановлен во время запуска (аптайм: {uptime_sec:.1f}с)", "INFO")
                    self.stop_event.set()
                    self.running_process = None
                    return False
                if getattr(self, "_may_retry_start", False) and _driver_still_busy(
                    exit_code, self._get_recent_output_tail(8)
                ):
                    self._driver_busy = True
                    self.stop_event.set()
                    self.running_process = None
                    return False
                if getattr(self, "_may_retry_start", False) and self._reset_foreign_driver(exit_code):
                    self._driver_busy = True
                    self.stop_event.set()
                    self.running_process = None
                    return False
                reason = self._guess_start_failure_reason(exit_code)
                self._log_driver_facts()
                diagnostics = self._build_startup_diagnostics(exit_code, uptime_sec)
                self.last_start_error = (
                    f"Оркестратор завершился сразу после запуска (код: {exit_code}, "
                    f"аптайм: {uptime_sec:.1f}с). Причина: {reason}"
                )
                self.last_exit_info = {
                    "exit_code": int(exit_code),
                    "uptime_sec": round(uptime_sec, 2),
                    "reason": reason,
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "config_path": self.last_launch_config_path,
                    "command": list(self.last_launch_command),
                    "recent_output": self._get_recent_output_tail(8),
                }
                log(self.last_start_error, "ERROR")
                self._emit(f"[❌ ERROR] {self.last_start_error}")
                self._emit_startup_diagnostics(diagnostics)
                self._refuse_redirects_if_filter_refused()
                # падение движка при запуске — в автоотчёт с выводом движка (2026-12-21: 0xC0000005 через 2,4 с
                # пришёл только строкой ошибки, без журнала)
                _send_engine_report(int(exit_code), {
                    "exit_code": int(exit_code), "uptime_s": round(uptime_sec, 1), "early": True,
                    "output": list(self.last_exit_info.get("recent_output") or [])[-8:]})
                self.stop_event.set()
                self.running_process = None
                return False

            if not self._startup_ready:
                log(
                    f"winws2 жив, но не сообщил о готовности за {_STARTUP_READY_TIMEOUT_SEC:g} с; "
                    "считаем запуск оркестратора состоявшимся",
                    "WARNING",
                )

            log(f"Оркестратор запущен (PID: {self.running_process.pid})", "INFO")
            self._emit(f"[INFO] Оркестратор запущен (PID: {self.running_process.pid})")
            self._emit(f"[INFO] Лог сессии: {self.current_log_id}")
            self._emit(f"[INFO] {self._session_facts()}")
            if total_locked:
                self._emit(f"[INFO] Закреплено сайтов: {total_locked}")
            self._emit("[INFO] Сайт, который открылся как раньше, пишется строкой не чаще раза в 10 минут, остальные разы — числом в «КАРТИНЕ за 5 минут»")
            threading.Thread(target=self._report_hosts_sinks, name="hosts-foreign-blocks", daemon=True).start()
            return True

        except Exception as e:
            self.last_start_error = self._start_exception_text(e)
            log(self.last_start_error, "INFO" if launch_trouble_level(self.last_start_error) == "INFO" else "ERROR")
            return False

    def _start_exception_text(self, error: Exception) -> str:
        """Отказ Windows словами и с советом. Раньше человек видел «[WinError 225] Операция не была успешно завершена…»
        и не знал, что движок не пустил его антивирус (отчёт 22.0.1.123)."""
        if not isinstance(error, OSError):
            return f"Ошибка запуска оркестратора: {error}"
        from winws_runtime.health.startup_error_diagnosis import diagnose_startup_error, diagnosis_sentence

        diagnosis = diagnose_startup_error(error, self.winws_exe)
        log(diagnosis, "INFO")
        return f"{EXE_NAME_WINWS2} не запустился. {diagnosis_sentence(diagnosis)}"

    def _session_facts(self) -> str:
        """Первая строка запуска: чем и с чем он работает. Раньше версию программы и число закрытых адресов в чужом
        журнале приходилось угадывать, и старые запуски путались с новыми (автоотчёты 2026-12-22)."""
        import platform

        facts = []
        try:
            from config.build_info import APP_VERSION

            facts.append(f"Zapret {APP_VERSION}")
        except Exception:
            hidden_error()
        facts.append(f"{platform.system()} {platform.release()} ({platform.version()[:24]})")
        # отчёт 6d0317 (30.12.2026): движок упал на команде, которая упасть не может — так ведёт себя сбоящий процессор, а какой он, в
        # журнале не было
        from platforms.windows.machine_facts import processor_name

        facts.extend(filter(None, [processor_name()]))
        try:
            from reports.hints import engine_hints_path

            with open(engine_hints_path(self.data_path), encoding="utf-8", errors="replace") as f:
                facts.append(f"подсказок других людей: {sum(1 for line in f if line.strip())}")
        except Exception:
            hidden_error()
            facts.append("подсказок других людей: нет")
        try:
            from orchestra.address_redirect import active as redirects
            from orchestra.closed_addresses import active as closed

            facts.append(f"закрытых адресов: {len(closed(self._closed_ips_path()))}, подмен адресов: {len(redirects(self._redirects_path()))}")
        except Exception:
            hidden_error()
        return "Запуск: " + " · ".join(facts)

    def _report_hosts_sinks(self) -> None:
        """Чужие строки hosts «0.0.0.0 сайт» закрывают сайт раньше движка: в журнале запуска о таком сайте иначе ни
        строки (porno365.plus у владельца 2026-12-19, ERR_NAME_NOT_RESOLVED). Сообщает ``hosts.foreign_blocks``."""
        try:
            from hosts.foreign_blocks import log_text, scan

            text = log_text(scan())
        except Exception as e:
            log(f"Оркестратор: проверка чужих строк hosts не удалась: {e}", "DEBUG")
            return
        if text:
            self._emit(f"[WARNING] {text[0].upper()}{text[1:]}")

    def _read_output(self):
        """Вывод winws2: без --debug это несколько строк о запуске и ошибки."""
        process = self.running_process
        if process is None or process.stdout is None:
            self._startup_signal.set()
            return
        try:
            for raw in process.stdout:
                line = raw.rstrip("\r\n")
                if not line.strip():
                    continue
                self._remember_output_line(line)
                self._write_session_log(f"[{ENGINE_WINWS2}] {line}")
                if _ENGINE_READY_MARKER in line and not self._startup_ready:
                    self._startup_ready = True
                    self._startup_signal.set()
                    continue
                if _ENGINE_COMPLAINT.match(line):
                    _report_engine_line(line)
                if self._looks_like_error_output_line(line) and (self._is_startup_phase() or "orchestra" in line):
                    self._forward_startup_raw_output(datetime.now().strftime("%H:%M:%S"), line)
        except Exception as e:
            log(f"Ошибка чтения вывода {ENGINE_WINWS2}: {e}", "DEBUG")
        finally:
            # вывод закончился : процесс умер или остановлен
            self._startup_signal.set()
            if self._startup_ready and not getattr(self, "_stopping", False) and process is self.running_process:
                self._engine_died(process)

    # не больше трёх перезапусков за десять минут: движок, который падает сразу, не перезапускается по кругу
    _REVIVE_LIMIT = 3
    _REVIVE_WINDOW_S = 600.0

    def _engine_died(self, process) -> None:
        """Движок закрылся сам, без «Стоп» (его убила другая программа или он упал): обход выключен, а программа
        этого не замечала (владелец 2026-12-19: winws2 закрыли в 01:51, страница показывала «работает», сайты не
        открывались 15 минут). Причина пишется в журнал, и движок запускается снова."""
        try:
            process.wait(timeout=2)
        except Exception:
            hidden_error()
        code = process.poll()
        from utils.session_end import TERMINATED_BY_SYSTEM, is_ending

        # выключение компьютера: до 22.0.1.110 каждое писалось тревогой «закрыла система или другая программа» (247 человек)
        if is_ending(_SESSION_END_WAIT_S if code == TERMINATED_BY_SYSTEM else 0.0) or getattr(self, "_stopping", False):
            log(f"Движок обхода остановлен вместе с сеансом Windows (код {code})", "INFO")
            return
        if code == TERMINATED_BY_SYSTEM:
            # сеанс не кончается: движок закрыла другая программа. Обход поднимается снова
            log(f"Движок обхода закрыла система или другая программа (код {code}) — запускаю его снова", "WARNING")
            self._emit("[WARNING] Движок обхода закрыла система или другая программа — запускаю его снова")
            self._schedule_revive(process)
            return
        from winws_runtime.engine.process_control import ENGINE_KILL_EXIT_CODE

        if code == ENGINE_KILL_EXIT_CODE:
            # этим кодом движок закрывает только сам Zapret, а мы его не закрывали (автоотчёт ZAP-07CE, 26.12.2026)
            text = f"Движок обхода закрыла другая копия Zapret, она открыта одновременно с этой (код {code}): оставьте одну. Запускаю его снова"
            log(text, "WARNING")
            self._emit(f"[WARNING] {text}")
            self._schedule_revive(process)
            return
        from winws_runtime.health.post_mortem import is_outside_exit_code, log_memory_after_stack_overflow

        log_memory_after_stack_overflow(code)
        said = relevant_error_line("\n".join(getattr(self, "_recent_output_lines", ())), fallback="none")
        if is_outside_exit_code(-1 if code is None else code) and not said:
            who = "Движок обхода закрыла другая программа или диспетчер задач"
        else:
            who = "Движок обхода закрылся сам"
        text = f"{who} (код {code}{', он сообщил: ' + said[:200] if said else ''}) — обход не работал, запускаю его снова"
        _send_engine_report(code, {"exit_code": code})
        log(text, "WARNING")
        self._emit(f"[WARNING] {text}")
        self._schedule_revive(process)

    def _schedule_revive(self, process) -> None:
        """Движок снова, через 2 с; не чаще _REVIVE_LIMIT раз за 10 минут и не во время завершения сеанса Windows."""
        from utils.session_end import is_ending

        now = time.monotonic()
        recent = [t for t in getattr(self, "_revived_at", []) if now - t < self._REVIVE_WINDOW_S]
        if len(recent) >= self._REVIVE_LIMIT:
            log(f"Движок обхода закрывается снова и снова ({len(recent)} раза за 10 минут) — не перезапускаю", "ERROR")
            self._emit("[ERROR] Движок обхода закрывается снова и снова — нажмите «Запустить» или пришлите журнал")
            return
        self._revived_at = recent + [now]

        def _revive() -> None:
            time.sleep(2.0)
            if getattr(self, "_stopping", False) or self.running_process is not process or is_ending():
                return
            self.stop_event.set()
            events = self.events_thread
            if events is not None and events is not threading.current_thread():
                events.join(timeout=_READER_JOIN_TIMEOUT_SEC)
            with self._lifecycle:
                if getattr(self, "_stopping", False) or self.running_process is not process:
                    return  # пока ждали, движок уже остановили или запустили
                self.running_process = None
                started = self.start()
            if not started:
                log(f"Движок обхода не запустился снова: {self.last_start_error}", "ERROR")

        threading.Thread(target=_revive, name="orchestra-revive", daemon=True).start()

    _PICTURE_EVERY_S = 300.0

    def _read_events(self):
        stop = self.stop_event
        tail = EventTail(self.events_path)
        started = last_picture = time.time()
        disk_use = DiskUse()
        disk_use.start(int(getattr(self.running_process, "pid", 0) or 0))
        PAUSES.start()
        while True:
            stopping = stop.wait(_EVENTS_POLL_SEC)
            PAUSES.look()
            for event in tail.read():
                self._take_event(event)
            now = time.time()
            if stopping or now - last_picture >= self._PICTURE_EVERY_S:
                # сводка по сайтам с бедой: как их блокируют и что сработало (владелец 2026-12-19: «улучши логи»)
                self._write_picture(since=started if stopping else last_picture, final=stopping)
                disk_line = disk_use.line("ДИСК после прошлой сводки" if stopping else "ДИСК за 5 минут")
                if disk_line:
                    self._write_session_log(disk_line)
                last_picture = now
            self._flush_session_log(close=stopping)
            if stopping:
                break

    def _write_network_card(self) -> None:
        from orchestra.network_card import card_line

        line = card_line()
        if line:
            self._write_session_log(line)

    def _take_event(self, event) -> None:
        """Одно неудачное событие не останавливает чтение остальных. Раньше ошибка роняла весь поток: до конца запуска
        программа не видела ни удач, ни закрытых адресов (автоотчёт 2026-12-22, ZAP-F23A-F4DD-2E2A: Windows не дала
        создать поток, «can't start new thread»)."""
        try:
            self._handle_event(event)
        except Exception as e:
            seen = self.__dict__.setdefault("_event_errors", {})
            key = (type(e).__name__, str(e)[:120])
            seen[key] = seen.get(key, 0) + 1
            if seen[key] == 1:
                kind = event.get("ev") if isinstance(event, dict) else type(event).__name__
                log(f"Оркестратор: событие движка «{kind}» не обработано ({key[0]}: {e}), чтение остальных продолжается; "
                    f"потоков в программе: {threading.active_count()}", "ERROR")

    def _write_picture(self, *, since: float, final: bool) -> None:
        try:
            from orchestra.block_picture import summary_lines

            with self._events_lock:
                events = [event for _n, event in self._events]
            title = "ИТОГ ЗАПУСКА" if final else "КАРТИНА за 5 минут"
            for line in summary_lines(events, since=since, title=title, limit=25 if final else 12, quiet=self.__dict__.pop("_quiet_successes", None)):
                self._write_session_log(line)
            # how fast each strategy opened the sites (owner 2026-12-19: «открывать максимально быстро»)
            from orchestra.block_picture import speed_lines

            speed_title = "СКОРОСТЬ ЗА ЗАПУСК" if final else "СКОРОСТЬ за 5 минут"
            for line in speed_lines(events, since=since, title=speed_title, limit=25 if final else 12):
                self._write_session_log(line)
        except Exception as e:
            log(f"Оркестратор: сводка по сайтам не собрана: {e}", "DEBUG")

    def events_since(self, seq: int) -> tuple[int, list[dict]]:
        """События с номером больше seq: (последний номер, события)."""
        with self._events_lock:
            items = [event for number, event in self._events if number > seq]
            return self._event_seq, items

    # ==================== CLOSED ADDRESS -> WORKING ONE ====================

    def _closed_ips_path(self) -> str:
        return os.path.join(getattr(self, "data_path", "") or ".", "closed-ips.txt")

    def _watch_closed(self) -> None:
        """Закрытые по IP адреса перепроверяются каждые RECHECK_S: снова отвечает — снова подбор стратегий."""
        from orchestra.closed_addresses import RECHECK_S, remove, reopened

        if getattr(self, "_closed_watch", None) is not None:
            return

        def _loop() -> None:
            while True:
                time.sleep(RECHECK_S)
                if not self.is_running() or getattr(self, "_stopping", False):
                    continue
                try:
                    back = reopened(self._closed_ips_path())
                    if back and remove(self._closed_ips_path(), back):
                        text = f"Адрес снова отвечает — на нём снова подбираются стратегии: {', '.join(back)}"
                        log(f"Оркестратор: {text}", "INFO")
                        self._emit(f"[INFO] {text}")
                except Exception as e:
                    log(f"Оркестратор: перепроверка закрытых адресов не удалась: {e}", "DEBUG")

        self._closed_watch = threading.Thread(target=_loop, name="closed-address-recheck", daemon=True)
        self._closed_watch.start()

    def _note_closed(self, ip: str, *, tls: bool = False) -> None:
        """Проба признала адрес закрытым (по IP или TLS к нему целиком): движок перестаёт перебирать на нём
        стратегии (на час, перепроверка каждые 2 минуты)."""
        from orchestra.closed_addresses import add

        if add(self._closed_ips_path(), ip, tls=tls):
            what = "TLS к нему режут целиком, заменить его нечем" if tls else "закрыт по IP"
            log(f"Оркестратор: адрес {ip}: {what} — без перебора стратегий, пока снова не ответит (не дольше часа)", "INFO")
        self._watch_closed()

    def _redirects_path(self) -> str:
        return os.path.join(getattr(self, "data_path", "") or ".", "redirects.json")

    def _engine_env(self) -> dict:
        from orchestra.address_redirect import active, env_value

        env = dict(os.environ)
        # окно соединений, открытых через wssize, движок возвращает сам (winnative/winfix.c): без этого «молчащий» сервер YouTube
        # открывался, но видео шло со скоростью 32 КБ/с (замер на российской линии 2026-12-25; с возвратом — около 1800)
        env["WN_WINDOW"] = "1"
        pairs = [] if getattr(self, "_redirects_refused", False) else active(self._redirects_path())
        if pairs:
            env["WN_REDIRECT"] = env_value(pairs)
        else:
            env.pop("WN_REDIRECT", None)
        # тяжёлая передача к серверу, которому обход не нужен, идёт мимо движка; 0 — выключено в настройках
        env.pop("WN_DIRECT", None)
        if not get_orchestra_heavy_direct():
            env["WN_DIRECT"] = "0"
        return env

    def _refuse_redirects_if_filter_refused(self) -> None:
        """WinDivert не принял фильтр, а в нём были подменённые адреса: до конца работы оркестратора — без подмены,
        следующая попытка запуска идёт без неё (запасной путь к пределу address_redirect.MAX_PAIRS)."""
        if getattr(self, "_redirects_refused", False) or not getattr(self, "data_path", ""):
            return
        from orchestra.address_redirect import active

        info = getattr(self, "last_exit_info", None) or {}
        output = [str(line) for line in info.get("recent_output") or []]
        pairs = active(self._redirects_path())
        # «заняты» (0x8032000A) Windows отвечает на любой фильтр: подмена ни при чём, а раньше её винили и выключали
        # до конца работы (журнал владельца 2026-12-22)
        if pairs and "error opening filter" in " ".join(output) and not _driver_still_busy(info.get("exit_code"), output):
            self._redirects_refused = True
            log(f"Оркестратор: фильтр WinDivert не принял подмену {len(pairs)} закрытых адресов — запуск без неё",
                "WARNING")

    def _redirect_filter_line(self) -> str:
        from orchestra.address_redirect import active, filter_text

        if not getattr(self, "data_path", "") or getattr(self, "_redirects_refused", False):
            return ""
        pairs = active(self._redirects_path())
        if not pairs:
            return ""
        path = os.path.join(self.user_lua_path, "redirect.filter.txt")
        try:
            os.makedirs(self.user_lua_path, exist_ok=True)
            with open(path, "w", encoding="ascii", newline="\n") as f:
                f.write(filter_text(pairs) + "\n")
        except OSError as e:
            log(f"Оркестратор: фильтр подмены адресов не записан: {e}", "WARNING")
            return ""
        # движок делит файл настроек по пробелам: «E:/Program Files (x86)/…» без кавычек обрывался на «E:/Program»,
        # и оркестратор не запускался вовсе (отчёт 22.0.1.88)
        return shlex.quote(f"--wf-raw-part=@{path.replace(chr(92), '/')}")

    def _add_redirect(self, bad: str, good: str, host: str) -> bool:
        """Рабочий соседний адрес найден: движок подменяет закрытый для всех сайтов на нём (перезапуск движка).
        True — подмена действует (новая или та же, что уже была)."""
        from orchestra.address_redirect import active, add

        if not add(self._redirects_path(), bad, good):
            return (bad, good) in active(self._redirects_path())
        text = f"Адрес {bad} закрыт: движок отправляет всё, что шло на него, на {good} (как у {host}) — на сутки"
        log(text, "INFO")
        self._emit(f"[INFO] {text}")

        threading.Thread(target=self.restart_soon, name="orchestra-redirect-restart", daemon=True).start()
        return True

    # ==================== WHICH PROGRAM ASKED FOR A SITE ====================

    def _site_apps_path(self) -> str:
        return os.path.join(self.data_path, "site_apps.json")

    def _site_apps(self) -> dict:
        """(протокол, сайт) -> {программа: когда видели}; читается с диска один раз."""
        apps = getattr(self, "_site_apps_cache", None)
        if apps is None:
            apps = {}
            try:
                import json

                with open(self._site_apps_path(), "r", encoding="utf-8") as f:
                    for pool, host, app, seen in json.load(f):
                        apps.setdefault((str(pool), str(host)), {})[str(app)] = float(seen)
            except (OSError, ValueError, TypeError):
                pass
            self._site_apps_cache = apps
            self._site_apps_saved = time.monotonic()
        return apps

    def _note_site_app(self, event: dict) -> None:
        app, host, pool = str(event.get("app") or "").strip(), str(event.get("host") or ""), str(event.get("pool") or "")
        if not app or not host or "/" in host:
            return
        with self._events_lock:
            apps = self._site_apps()
            known = apps.setdefault((pool, host), {})
            fresh = app not in known
            known[app] = float(event.get("t") or time.time())
        if time.monotonic() - getattr(self, "_site_apps_saved", 0.0) > (5 if fresh else 60):
            self._save_site_apps()

    def _save_site_apps(self) -> None:
        import json

        with self._events_lock:
            rows = [[pool, host, app, seen] for (pool, host), apps in self._site_apps().items() for app, seen in apps.items()]
            self._site_apps_saved = time.monotonic()
        # не больше 20 000 строк: старые уходят первыми
        rows.sort(key=lambda row: row[3])
        try:
            os.makedirs(self.data_path, exist_ok=True)
            tmp = self._site_apps_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rows[-20000:], f, ensure_ascii=False)
            os.replace(tmp, self._site_apps_path())
        except OSError as e:
            log(f"Оркестратор: не удалось сохранить программы сайтов: {e}", "DEBUG")

    def apps_for(self, pool: str, host: str) -> tuple[str, ...]:
        """Программы, которые открывали этот сайт, последние сначала (таблица сайтов, 2026-12-19)."""
        with self._events_lock:
            apps = dict(self._site_apps().get((str(pool), str(host)), {}))
        return tuple(app for app, _seen in sorted(apps.items(), key=lambda item: -item[1]))

    def _remember_event(self, event: dict) -> None:
        kind = str(event.get("ev") or "")
        if kind == "addr_fallback":
            from reports.public import submit_address

            action = "redirect" if event.get("redirect") else "hosts" if event.get("ip") else "noname" if event.get("noname") else "probe"
            submit_address(str(event.get("host") or ""), str(event.get("bad_ip") or ""),
                           str(event.get("probe") or event.get("probe_was") or ""), action)
        if kind in ("line_up", "relock", "dpi_changed", "part", "hung", "resumed", "chat_end", "unjudged", "rest", "rest_over"):
            # как часто неудачи были не о стратегиях: по этим счётчикам видно, не ошибается ли сам признак
            from reports.public import submit_feature

            submit_feature("orchestra", kind, str(event.get("pool") or ""), ms=float(event.get("sec") or 0) * 1000)
        if kind in ("portal", "portal_over"):
            from reports.public import submit_feature

            submit_feature("orchestra", kind, str(event.get("loc") or ""), ms=float(event.get("sec") or 0) * 1000)
            self.provider_page = (str(event.get("loc") or "") or "страница провайдера") if kind == "portal" else ""
        if kind in ("direct", "direct_light", "direct_over", "direct_slow", "direct_off", "direct_no"):
            from reports.public import submit_feature

            submit_feature("orchestra", kind, str(event.get("code") or event.get("why") or event.get("pool") or ""))
        if kind == "ask_slow":
            from reports.public import submit_feature

            submit_feature("orchestra", kind, "", ms=float(event.get("ms") or 0))
        if kind in ("tunnel", "tunnel_past", "tunnel_over"):
            from reports.public import submit_feature

            # имя туннеля человек придумывает сам, в отчёт идёт только драйвер
            submit_feature("orchestra", kind, str(event.get("driver") or ""), ms=float(event.get("sec") or 0) * 1000)
            self._note_tunnel(event, kind != "tunnel_over")
        if event.get("app"):
            self._note_site_app(event)
        self.session_stats().add(event)
        with self._events_lock:
            self._event_seq += 1
            self._events.append((self._event_seq, event))
            self.session_counts[kind] = self.session_counts.get(kind, 0) + 1
            self.last_event_at = time.time()
            # kept here so the page does not scan all events twice a second (status.facts_from)
            stamp = float(event.get("t") or 0)
            if kind == "dpi_changed":
                self.last_dpi_change_at = max(getattr(self, "last_dpi_change_at", 0.0), stamp)
            elif kind == "unlock":
                self.last_unlock_at = max(getattr(self, "last_unlock_at", 0.0), stamp)

    def _note_tunnel(self, event: dict, begins: bool) -> None:
        name = str(event.get("name") or event.get("driver") or "без имени")
        with self._events_lock:
            tunnels = dict(getattr(self, "vpn_tunnels", {}) or {})
            tunnels.pop(name, None)
            if begins:
                tunnels[name] = name
            self.vpn_tunnels = tunnels

    def _start_unanswered_watch(self, process) -> None:
        """Соединения, оставшиеся без ответа на SYN (бан по IP): движок их не видит, видит таблица TCP Windows
        (orchestra.unanswered_watch). Наблюдение живёт, пока жив этот процесс движка."""
        try:
            from orchestra.unanswered_watch import start_watch

            start_watch(
                emit=self._handle_event,
                running=lambda: self.running_process is process and process.poll() is None,
                known_names=self._names_seen_on,
            )
        except Exception as e:
            log(f"Оркестратор: наблюдение за соединениями без ответа не запущено: {e}", "DEBUG")

    def _names_seen_on(self, address: str) -> list[str]:
        """Имена сайтов, которые движок уже видел на этом адресе (из его событий)."""
        key = str(address or "").strip().casefold()
        with self._events_lock:
            hosts = [str(event.get("sni") or event.get("host") or "") for _n, event in self._events
                     if str(event.get("ip") or "").strip().casefold() == key and event.get("ev") in ("success", "fail", "choose")]
        return list(dict.fromkeys(host.removesuffix("#6") for host in reversed(hosts) if host and "/" not in host))

    def _handle_event(self, event: dict) -> None:
        from reports.public import submit_engine_event

        submit_engine_event(event)  # итоги подбора — в автоотчёт (reports): сложатся за 10 минут
        ip_key = str(event.get("ip") or "").strip().strip("[]").casefold()
        if event.get("ev") == "syn_broken" and ip_key:
            self._syn_broken_at[ip_key] = time.monotonic()
        if event.get("ev") == "unreach" and time.monotonic() - self._syn_broken_at.get(ip_key, -1e9) < SYN_BROKEN_HOLD_S:
            # this silence is the strategy's (data in the SYN), the engine already counted it: not a closed address
            return
        if event.get("ev") == "unreach":
            self._note_unreachable(event)
            from winws_runtime.runtime.stale_connections import BROWSERS

            app = str(event.get("app") or "").casefold()
            if not event.get("hosts_names") and (event.get("host") or not app or app in BROWSERS):
                # hosts туда не ведёт: сайту ищется другой адрес, как после «адрес закрыт»; имя, если его нет,
                # ищется по сертификатам соседних адресов (без имени — только для браузеров: у Telegram и игр свои
                # адреса, сайта там нет)
                self._find_fallback(event)
        if event.get("ev") == "addr_blocked":
            self._find_fallback(event)
        if event.get("ev") == "fail" and str(event.get("pool") or "") in ("tls", "quic"):
            self._stub_watch().suspect(event)
        if event.get("ev") == "browser_refuses" and self._check_certificate(event):
            return  # строка появится, когда программа посмотрит сертификат сама
        self._remember_event(event)
        self._watch_provider(event)
        kind = event.get("ev")
        host = str(event.get("host") or "")
        strategy = str(event.get("strategy") or "")
        if kind == "lock" and str(event.get("pool") or "") == "dns":
            # the engine found a DNS server whose answers are forged: Windows keeps the forged «no such name»
            # in its cache for minutes, so the cache goes now (owner 2026-12-18, ru.euronews.com)
            self._flush_dns_cache(host)
        if kind == "lock" and self.lock_callback:
            self.lock_callback(host, strategy)
        elif kind in ("unlock", "reset") and self.unlock_callback:
            self.unlock_callback(host)
        if kind in ("fail", "unlock", "lock"):
            self._forget_success(event)
        if kind == "success" and self._repeat_success(event):
            return  # counted (events, reports, the counters of the page), only the line of the log is left out
        text = format_event(self._with_pauses(event) if kind == "lag" else event)
        if text:
            self._emit(text)

    @staticmethod
    def _with_pauses(event: dict) -> dict:
        """Не спал ли компьютер и не стояла ли в те же секунды сама программа (отчёты d7bb55 и 58fc18, 30.12.2026)."""
        seconds = float(event.get("ms") or 0) / 1000.0
        slept = PAUSES.slept_during(seconds)
        if slept:
            return {**event, "slept_s": slept}
        PAUSES.engine_stood(seconds)
        return {**event, "program_s": PAUSES.program_near(seconds)}

    def _watch_provider(self, event: dict) -> None:
        """Молчат сайты, которым обход не нужен: дело в провайдере (orchestra.provider_watch), и человек об этом узнаёт."""
        from orchestra import provider_watch

        watch = self.__dict__.get("_provider")
        if watch is None:
            rows = self.store.rows("SELECT host, id, ok, fail FROM host_stat WHERE pool='tls' AND id LIKE 'pass%'")
            watch = self.__dict__["_provider"] = provider_watch.ProviderWatch(provider_watch.proven_from(rows), is_home=self._home_networks())
        change = watch.note(event)
        if change is None:
            return
        from reports.public import submit_feature

        submit_feature("orchestra", change["ev"], "forgotten" if change["forgotten"] else "", ms=change["sec"] * 1000.0)
        self._remember_event(change)
        self._emit(provider_watch.log_line(change))
        provider_watch.tell(change, vpn=bool(getattr(self, "vpn_tunnels", None)))

    def provider_state(self) -> str:
        """«bad» — молчат и сайты без обхода, «good» — недавно открывались, «» — судить не по чему."""
        watch = self.__dict__.get("_provider")
        if watch is None:
            return ""
        return "bad" if watch.down_since else "good" if time.time() - watch.opened_at <= 900 else ""

    def session_stats(self):
        """Числа этого запуска для страницы (orchestra.session_stats)."""
        stats = self.__dict__.get("_session_stats")
        if stats is None:
            from orchestra.session_stats import SessionStats

            stats = self.__dict__["_session_stats"] = SessionStats()
        return stats

    def _home_networks(self) -> Callable[[str], bool]:
        """Сеть ли это российского сервиса (lists/ipset-ru-white.txt)."""
        home = getattr(self, "_home_set", None)
        if home is None:
            from orchestra.home_networks import load as load_home

            home = self._home_set = load_home(self.paths.shipped_lists_dir / "ipset-ru-white.txt")
        return home.contains

    def provider_down_since(self) -> float:
        """С какого времени у провайдера проблема; 0 — её нет."""
        watch = self.__dict__.get("_provider")
        return float(watch.down_since) if watch is not None else 0.0

    def _repeat_success(self, event: dict, now: float | None = None) -> bool:
        """The same strategy succeeded on the same site for the same program within REPEAT_SUCCESS_QUIET_S: no new line.

        Owner's log 2026-12-21: 1417 of 3136 lines were Tailscale's STUN probes to its ~30 servers, 36 identical
        successes each. A change (another strategy, a failure in between) is written at once."""
        key = (str(event.get("pool") or ""), str(event.get("host") or ""), str(event.get("strategy") or ""),
               str(event.get("app") or "").casefold())
        moment = time.monotonic() if now is None else now
        seen = self.__dict__.setdefault("_success_seen", {})
        last = seen.get(key)
        # адрес без имени (узел Tailscale, участник раздачи) — один раз за запуск: 420 из 1125 строк журнала владельца
        # 2026-12-26 были о них, числа всё равно идут в «КАРТИНУ» по программам
        if last is not None and ("/" in key[1] or moment - last < REPEAT_SUCCESS_QUIET_S):
            if "/" not in key[1]:
                quiet = self.__dict__.setdefault("_quiet_successes", Counter())
                quiet[key[1]] += 1
            return True
        seen[key] = moment
        if len(seen) > 4096:
            for old in sorted(list(seen), key=lambda k: seen.get(k, 0.0))[:1024]:
                seen.pop(old, None)
        return False

    def _forget_success(self, event: dict) -> None:
        """A failure on the site: its next success is written again (the change is news)."""
        seen = self.__dict__.get("_success_seen")
        if not seen:
            return
        pool, host = str(event.get("pool") or ""), str(event.get("host") or "")
        # list(): another thread may be reading events too (22.0.1.90: «dictionary changed size during iteration»)
        for key in [k for k in list(seen) if k[0] == pool and k[1] == host]:
            seen.pop(key, None)

    def _stub_watch(self):
        """Заглушки провайдера вместо сайтов (orchestra.dns_stub)."""
        watch = self.__dict__.get("_stubs")
        if watch is None:
            from orchestra.dns_stub import StubWatch

            watch = self.__dict__["_stubs"] = StubWatch(tell=self._note_stub)
        return watch

    def _note_stub(self, stub) -> None:
        from reports import features

        features.dns_stub(stub.name, stub.bad_ip, fixed=bool(stub.ip))
        event = {"t": time.time(), "ev": "dns_stub", "pool": "tls", "host": stub.name, "strategy": "", "ok": 0, "fail": 0,
                 "n": 0, "ip": stub.ip, "bad_ip": stub.bad_ip}
        self._remember_event(event)
        self._emit(format_event(event))

    def _find_fallback(self, event: dict) -> None:
        """Адрес сайта закрыт провайдером: в фоне ищется другой адрес того же имени (orchestra.address_fallback),
        найденный пишется в hosts на сутки; итог — строкой журнала. Не чаще раза в полчаса на имя."""
        host, bad, pool = str(event.get("host") or ""), str(event.get("ip") or ""), str(event.get("pool") or "")
        if not bad:
            return
        try:
            port = int(event.get("port") or 443)
        except (TypeError, ValueError):
            port = 443
        # свои сети (Tailscale 100.64.0.0/10, домашняя, петля) провайдер не закрывает: 100.123.78.59:8449 на ПК
        # владельца 2026-12-20 был «закрыт по IP» — это устройство Tailscale, и проба шла не на тот порт
        try:
            import ipaddress

            address = ipaddress.ip_address(bad.strip("[]"))
            if (address.is_private or address.is_loopback or address.is_link_local or address.is_reserved
                    or (address.version == 4 and address in ipaddress.ip_network("100.64.0.0/10"))):
                return
        except ValueError:
            return
        try:
            from hosts.commands import names_on_address
            from hosts.hosts import _iter_managed_hosts_block_rows, safe_read_hosts_file

            # Адрес из файла hosts (посредник профиля) и имя, которое человек сам вписал профилем, — дело движка
            # hosts, а не этого поиска: проверки адресов hosts идут через обход и без этого фильтра выглядели как
            # «закрытый адрес» (e2e 2026-12-18: десятки сервисов получили «запасной адрес» поверх своего профиля)
            from hosts.proxy_domains import get_relay_addresses

            if names_on_address(bad):
                # посредник из hosts молчит на десятках стратегий: тот же сигнал беды, что и «не принимает
                # соединение» — адреса hosts перепроверяются сразу (e2e 2026-12-18: посредник GeoHide 193.233.112.67
                # держал wix, avast, zerossl и ещё десятки сайтов, а проверка шла только раз в шесть часов).
                # Проба hosts через такой посредник видит лишь «на приветствие нет ответа» и оставляла его:
                # приговор оркестратора (десятки стратегий без ответа) делает её ответ «мёртв» (hosts.engine_verdicts)
                if event.get("ev") != "addr_blocked" or not host:
                    self._note_unreachable({"ip": bad})
                    return

                # приговор только после пробы по уровням (владелец 2026-12-20: адрес из hosts, который на деле работает,
                # нельзя убирать из hosts по ошибке). Открыт (ответил TLS на чужое имя) — остаётся, режут имя сайта;
                # пропал интернет — ничего не решается; закрыт по IP или TLS режут целиком — осуждается и уходит из hosts
                def _judge_relay() -> None:
                    try:
                        from hosts.engine_verdicts import condemn
                        from orchestra.address_fallback import probe_address

                        probe = probe_address(bad, port=port)
                        result = {"t": time.time(), "ev": "addr_fallback", "pool": pool, "host": host, "strategy": "",
                                  "ok": 0, "fail": 0, "n": 0, "ip": "", "bad_ip": bad, "probe": probe.verdict,
                                  "tcp_ms": probe.tcp_ms, "ping": probe.ping, "tls": probe.tls, "hosts": True,
                                  "sni_block": probe.verdict == "sni_block"}
                        self._remember_event(result)
                        text = format_event(result)
                        if text:
                            self._emit(text)
                        if probe.verdict == "ip_banned":
                            condemn(bad, host)
                            self._note_closed(bad)
                            self._note_unreachable({"ip": bad})
                    except Exception as e:
                        log(f"Оркестратор: проба адреса hosts {bad} не удалась: {e}", "WARNING")

                threading.Thread(target=_judge_relay, name="hosts-address-probe", daemon=True).start()
                return
            if bad.casefold() in {str(a).strip().casefold() for a in get_relay_addresses()}:
                return
            rows = _iter_managed_hosts_block_rows((safe_read_hosts_file() or "").splitlines(keepends=True))
            if host and any(str(domain).strip().casefold() == host.casefold() for domain, _ip in rows):
                return
        except Exception:
            hidden_error()
            return
        # сеть российского сервиса провайдер не закрывает: молчание там — не повод для запасного адреса (iv.okcdn.ru
        # получил его на ПК владельца 2026-12-19)
        try:
            if self._home_networks()(bad):
                return
        except Exception:
            hidden_error()
        now = time.monotonic()
        seen = getattr(self, "_fallback_tried", None)
        if seen is None:
            seen = self._fallback_tried = {}
        # у googlevideo.com сайт один, а серверов тысячи: проба нужна каждому, а не одна на сайт в полчаса
        from orchestra.address_fallback import has_spare_servers

        key = bad if has_spare_servers(host) else host or bad
        if now - seen.get(key, -1e9) < 1800:
            return
        seen[key] = now

        def _search() -> None:
            try:
                from orchestra.address_fallback import (
                    apply_fallback, find_alternative, names_on_closed_address, probe_address,
                )
                from utils.probe_gate import user_run_active

                if user_run_active():
                    return
                # «молчит на много стратегий» ещё не «закрыт»: проба по уровням (владелец 2026-12-20 «тут нужно сложную
                # систему но правильную»). Подключение TCP молчит, а контрольные адреса отвечают — закрыт по IP, ищется
                # другой адрес; молчат и они — лежит сеть; адрес отвечает TLS на чужое имя (отказ тоже ответ) — режут имя
                # сайта, нужна стратегия, а не другой адрес (pic.cdnx365.com 2026-12-19). Пинг только для журнала
                probe = probe_address(bad, port=port)
                result = {"t": time.time(), "ev": "addr_fallback", "pool": pool, "host": host or bad, "strategy": "",
                          "ok": 0, "fail": 0, "n": 0, "ip": "", "bad_ip": bad, "probe": probe.verdict,
                          "tcp_ms": probe.tcp_ms, "ping": probe.ping, "tls": probe.tls,
                          "sni_block": probe.verdict == "sni_block", "spare": has_spare_servers(host)}
                self._remember_event(result)
                text = format_event(result)
                if text:
                    self._emit(text)
                # другой адрес — только когда закрыт сам адрес: всё остальное в hosts не пишется (владелец 2026-12-20).
                # «tls_silent» — подключение принято, а TLS молчит с любым именем (и с чужим, и с именем сайта на десятках
                # стратегий): если соседний адрес того же сайта отвечает с его именем, закрыт сам адрес, и движок
                # подменяет его рабочим без записи в hosts (владелец 2026-12-20, 7tv.io 65.109.41.220)
                if probe.verdict not in ("ip_banned", "tls_silent"):
                    return
                banned = probe.verdict == "ip_banned"
                if has_spare_servers(host):
                    # у серверов видео YouTube соседний адрес того же имени фильм не отдаёт (400/421), зато у плеера в
                    # каждом фильме есть второй сервер: закрытый запоминается, движок сразу отказывает плееру, и он
                    # берёт запасной (владелец 2026-12-22: «каждый googlevideo.com по-своему должен решаться»)
                    self._note_closed(bad, tls=not banned)
                    return
                if banned:
                    self._note_closed(bad)
                # имени нет, когда браузер спросил DNS сам (Chrome с DoH): его называют сертификаты соседей
                names = [host] if host else names_on_closed_address(bad)
                if not names:
                    result = {"t": time.time(), "ev": "addr_fallback", "pool": pool, "host": bad, "strategy": "",
                              "ok": 0, "fail": 0, "n": 0, "ip": "", "bad_ip": bad, "noname": True}
                    self._remember_event(result)
                    text = format_event(result)
                    if text:
                        self._emit(text)
                    return
                any_found = False
                for name in names:
                    found = find_alternative(name, bad)
                    any_found = any_found or bool(found.ip)
                    redirected = False
                    if banned:
                        applied = apply_fallback(found)
                        if applied and found.ip and event.get("ev") == "unreach":
                            # адрес не отвечает вовсе (а не молчит на одно имя): все имена закрытого адреса идут на
                            # рабочий соседний того же сайта (rt.pornhub.org без имени)
                            self._add_redirect(bad, found.ip, name)
                    elif found.ip and ":" not in bad and ":" not in found.ip:
                        # подмена в движке ведёт на рабочий адрес все имена закрытого, и hosts не меняется
                        applied = redirected = self._add_redirect(bad, found.ip, name)
                    else:
                        applied = apply_fallback(found)  # IPv6 движок не подменяет: остаётся строка hosts
                    result = {"t": time.time(), "ev": "addr_fallback", "pool": pool, "host": name, "strategy": "",
                              "ok": 0, "fail": 0, "n": found.tried, "ip": found.ip if applied else "", "bad_ip": bad,
                              "answers": found.answers, "candidates": found.candidates, "accepted": found.accepted,
                              "redirect": redirected, "probe_was": probe.verdict}
                    self._remember_event(result)
                    text = format_event(result)
                    if text:
                        self._emit(text)
                    if redirected:
                        break  # подмена адреса уже ведёт туда все имена
                if not banned and not any_found:
                    # TLS к адресу режут с любым именем, и другого рабочего адреса нет: стратегии тут бессильны
                    # (журнал пользователя 2026-12-20: Google по IPv6 2001:4860:4828:7716:: — 90 неудач на 47 стратегиях)
                    self._note_closed(bad, tls=True)
            except Exception as e:
                log(f"Оркестратор: поиск другого адреса для {host} не удался: {e}", "WARNING")

        threading.Thread(target=_search, name="address-fallback", daemon=True).start()

    def _flush_dns_cache(self, server: str) -> None:
        def _flush() -> None:
            try:
                from dns.commands import flush_dns_cache

                flush_dns_cache()
                log(f"Оркестратор: DNS-сервер {server} подменяют — кэш DNS Windows очищен", "INFO")
            except Exception as e:
                log(f"Оркестратор: кэш DNS не очищен: {e}", "WARNING")

        threading.Thread(target=_flush, name="dns-cache-flush", daemon=True).start()

    def _check_certificate(self, event: dict) -> bool:
        """Почему браузер отверг ответ и без обхода: программа сама смотрит сертификат (orchestra.certificate_check).
        True — смотрит в фоне и сама допишет событие. Один раз за запуск на имя и адрес."""
        name, ip = str(event.get("sni") or ""), str(event.get("ip") or "")
        if not name or not ip:
            return False
        known = self.__dict__.setdefault("_certificates", {})
        if (name, ip) in known:
            event.update(known[name, ip])
            return False
        known[name, ip] = {}

        def _look() -> None:
            try:
                from hosts.commands import names_on_address
                from orchestra.certificate_check import look

                found = known[name, ip] = look(ip, name, port=int(event.get("port") or 443))
                event.update(found)
                if found.get("cert") not in ("", "ok") and name in names_on_address(ip):
                    self._note_unreachable({"ip": ip})  # адрес вписала программа: его пора перепроверить
            except Exception as e:
                log(f"Оркестратор: сертификат {name} на {ip} посмотреть не удалось: {e}", "DEBUG")
            self._remember_event(event)
            self._emit(format_event(event))

        threading.Thread(target=_look, name="certificate-check", daemon=True).start()
        return True

    def _note_unreachable(self, event: dict) -> None:
        """Адрес не принимает соединение: журнал называет имена, которые ведёт туда hosts, а сами адреса
        hosts перепроверяются по этому сигналу (не чаще раза в полчаса на адрес)."""
        ip = str(event.get("ip") or "")
        try:
            from hosts.commands import names_on_address

            names = names_on_address(ip)
        except Exception as e:
            log(f"Оркестратор: не удалось прочитать hosts для {ip}: {e}", "DEBUG")
            return
        if not names:
            return
        event["hosts_names"] = names
        now = time.monotonic()
        checked = getattr(self, "_unreach_checked", None)
        if checked is None:
            checked = self._unreach_checked = {}
        if now - checked.get(ip, -1e9) < 1800:
            return
        checked[ip] = now

        def _recheck() -> None:
            try:
                from hosts.commands import recheck_after_unreachable

                recheck_after_unreachable(ip)
            except Exception as e:
                log(f"Оркестратор: проверка адресов hosts после {ip} не удалась: {e}", "WARNING")

        threading.Thread(target=_recheck, name="hosts-unreach-check", daemon=True).start()

    def stop(self) -> bool:
        """Останавливает оркестратор. True если выход процесса подтверждён."""
        self._stopping = True  # конец вывода движка после этого — остановка, а не падение (_engine_died)
        if not self._lifecycle.acquire(blocking=False):
            # движок сейчас запускается в другом потоке: закрыть его сразу, не дожидаясь конца запуска
            with self._join_lock:
                self._stops_waiting += 1
            try:
                process = self.running_process
                if process is not None and process.poll() is None:
                    stop_process(process, timeout=_PROCESS_STOP_TIMEOUT_SEC)
                self._lifecycle.acquire()
            finally:
                with self._join_lock:
                    self._stops_waiting -= 1
        try:
            self._stopping = True
            return self._stop()
        finally:
            self._lifecycle.release()

    def _stop_readers(self) -> None:
        self.stop_event.set()
        for reader in (self.output_thread, self.events_thread):
            if reader is not None and reader is not threading.current_thread():
                reader.join(timeout=_READER_JOIN_TIMEOUT_SEC)

    def _stop_for_restart(self) -> bool:
        """Остановка, после которой обход обязательно включится снова. 22.0.1.90, отчёт c702: движок не вышел за 5 с,
        перезапуск на этом бросили, движок закрылся чуть позже — и человек 26 минут сидел без обхода."""
        if self.stop():
            return True
        process = self.running_process
        started = time.monotonic()
        if process is None or wait_process_exit(process, _LATE_EXIT_WAIT_SEC):
            log(f"winws2 закрылся с опозданием (ещё {time.monotonic() - started:.1f} с), перезапуск продолжается", "WARNING")
            return self.stop()
        self._stopping = False  # прежний движок работает дальше; закроется позже — его поднимет _engine_died
        return False

    def _engine_leaves(self, process) -> bool:
        """Движок уже завершён, но Windows его ещё закрывает: дождаться. True — работать он больше не будет."""
        pid = int(getattr(process, "pid", 0) or 0)
        if not process_is_leaving(pid):
            return process.poll() is not None
        if wait_leaving_processes((pid,), _LATE_EXIT_WAIT_SEC):
            # он числится копией с тем же фильтром: следующий движок запускается рядом (--wf-dup-check=0)
            self.handoff = True
        return True

    def _stop(self) -> bool:
        if getattr(self, "_site_apps_cache", None):
            self._save_site_apps()
        if not self.is_running():
            # движок уже закрыт (его закрыли снаружи): потоки чтения прошлого запуска останавливаются и здесь,
            # иначе после «Запустить» события читали два потока и каждая строка журнала шла дважды (2026-12-19)
            self._stop_readers()
            self.running_process = None
            self._apply_pending_changes()
            return True

        try:
            process = self.running_process
            if not stop_process(process, timeout=_PROCESS_STOP_TIMEOUT_SEC) and not self._engine_leaves(process):
                log(
                    f"winws2 оркестратора не завершился за {_PROCESS_STOP_TIMEOUT_SEC:g} с "
                    f"(PID: {getattr(process, 'pid', '?')})",
                    "ERROR",
                )
                return False

            self._stop_readers()

            # движок сохранил знания при выходе : теперь база наша
            self._apply_pending_changes()

            log("Оркестратор остановлен", "INFO")
            self._emit("[INFO] Оркестратор остановлен")
            if self.current_log_id:
                self._emit(f"[INFO] Лог сохранён: {self.current_log_id}")

            self.current_log_id = None
            self.running_process = None
            self._release_session_log()
            return True

        except Exception as e:
            log(f"Ошибка остановки оркестратора: {e}", "ERROR")
            return False

    def restart(self) -> bool:
        """Перезапуск (stop + start). Изменения из интерфейса зовут restart_soon()."""
        with self._lifecycle:
            return self._restart()

    def _restart_waits_for_game(self) -> bool:
        """Игра с защитой не даст новому движку открыть фильтры: прежний работает дальше, изменение ждёт её конца."""
        from winws_runtime.health.game_protection import keeps_running_text, refusing_protection
        from winws_runtime.runtime.protection_wait import ProtectionWait

        protection = refusing_protection()
        if not protection:
            return False
        if getattr(self, "_game_wait", None) is None:
            self._game_wait = ProtectionWait(self._restart_after_game)
        if not self._game_wait.waiting():
            text = keeps_running_text(protection, "Изменение применится само")
            log(f"Перезапуск оркестратора отложен: {text}", "INFO")
            self._emit(f"[INFO] {text}")
        return self._game_wait.arm()

    def _restart_after_game(self) -> None:
        with self._lifecycle:
            if self.is_running() and not self._stopping:
                self._restart()

    def _restart(self) -> bool:
        was_running = self.is_running()
        if was_running and self._restart_waits_for_game():
            return True
        if was_running:
            log("Перезапуск оркестратора...", "INFO")
            self._emit("[INFO] Перезапуск оркестратора...")
            if not self._stop_for_restart():
                log("Не удалось остановить оркестратор для перезапуска: прежний движок работает дальше", "ERROR")
                return False
        if self._stops_waiting:
            log("Перезапуск отменён: оркестратор останавливают", "INFO")
            return False
        started = self.start()
        self.handoff = False
        if not started:
            if self._stopping:
                return False
            log("Не удалось запустить оркестратор после остановки", "ERROR")
            return False
        log("Оркестратор перезапущен", "INFO")
        return True

    def is_running(self) -> bool:
        if self.running_process is None:
            return False
        return self.running_process.poll() is None

    def get_pid(self) -> Optional[int]:
        if self.running_process is not None:
            return self.running_process.pid
        return None

    # ==================== WHITELIST METHODS ====================

    def load_whitelist(self) -> set:
        """Загружает whitelist из settings.sqlite3 + добавляет системные домены"""
        # 1. Очищаем
        self.user_whitelist = []
        self.whitelist = set()
        
        # 2. Добавляем системные (DEFAULT_WHITELIST_DOMAINS)
        self.whitelist.update(DEFAULT_WHITELIST_DOMAINS)
        default_count = len(DEFAULT_WHITELIST_DOMAINS)
        
        # 3. Загружаем пользовательские из settings.sqlite3
        try:
            self.user_whitelist = list(get_orchestra_whitelist_user_domains())
            self.whitelist.update(self.user_whitelist)
            if self.user_whitelist:
                log(f"Загружен whitelist: {default_count} системных + {len(self.user_whitelist)} пользовательских", "DEBUG")
            else:
                log(f"Загружен whitelist: {default_count} системных доменов", "DEBUG")
        except Exception as e:
            log(f"Ошибка загрузки whitelist: {e}", "DEBUG")
        
        return self.whitelist

    def save_whitelist(self):
        """Сохраняет пользовательский whitelist в settings.sqlite3."""
        try:
            set_orchestra_whitelist_user_domains(list(self.user_whitelist))
            log(f"Сохранено {len(self.user_whitelist)} пользовательских доменов в whitelist", "DEBUG")
        except Exception as e:
            log(f"Ошибка сохранения whitelist: {e}", "ERROR")

    def is_default_whitelist_domain(self, domain: str) -> bool:
        """Проверяет, является ли домен системным (нельзя удалить)"""
        return _is_default_whitelist_domain(domain)

    def get_whitelist(self) -> list:
        """
        Возвращает полный whitelist (default + user) с пометками о типе.
        
        Returns:
            [{'domain': 'vk.com', 'is_default': True}, ...]
        """
        # Загружаем если ещё не загружен
        if not self.whitelist:
            self.load_whitelist()
        
        result = []
        for domain in sorted(self.whitelist):
            result.append({
                'domain': domain,
                'is_default': self.is_default_whitelist_domain(domain)
            })
        return result

    def add_to_whitelist(self, domain: str) -> bool:
        """Добавляет домен в пользовательский whitelist"""
        domain = domain.strip().lower()
        if not domain:
            return False

        # Загружаем текущий whitelist если ещё не загружен
        if not self.whitelist:
            self.load_whitelist()

        # Проверяем что не в системном списке
        if self.is_default_whitelist_domain(domain):
            log(f"Домен {domain} уже в системном whitelist", "DEBUG")
            return False

        # Проверяем что ещё не добавлен пользователем
        if domain in self.user_whitelist:
            log(f"Домен {domain} уже в пользовательском whitelist", "DEBUG")
            return False

        # Добавляем
        self.user_whitelist.append(domain)
        self.whitelist.add(domain)
        self.save_whitelist()
        # Регенерируем whitelist.txt и сразу просим запущенный winws2 его перечитать
        self._generate_whitelist_file()
        self._reload_running_engine_lists()
        log(f"Добавлен в whitelist: {domain}", "INFO")
        return True

    def remove_from_whitelist(self, domain: str) -> bool:
        """Удаляет домен из пользовательского whitelist"""
        domain = domain.strip().lower()

        # Загружаем текущий whitelist если ещё не загружен
        if not self.whitelist:
            self.load_whitelist()

        # Нельзя удалить системный домен
        if self.is_default_whitelist_domain(domain):
            log(f"Нельзя удалить {domain} из системного whitelist", "WARNING")
            return False

        # Проверяем что домен действительно добавлен пользователем
        if domain not in self.user_whitelist:
            log(f"Домен {domain} не найден в пользовательском whitelist", "DEBUG")
            return False

        # Удаляем
        self.user_whitelist.remove(domain)
        self.whitelist.discard(domain)
        self.save_whitelist()
        # Регенерируем whitelist.txt и сразу просим запущенный winws2 его перечитать
        self._generate_whitelist_file()
        self._reload_running_engine_lists()
        log(f"Удалён из whitelist: {domain}", "INFO")
        return True

    def _reload_running_engine_lists(self) -> None:
        """Просит запущенный winws2 перечитать whitelist.txt без перезапуска.

        Файл передан движку как ``--hostlist-exclude=user/lua/whitelist.txt``
        (circular-config.txt), поэтому после его пересборки достаточно
        сигнала «перечитать списки». Если оркестратор не запущен, делать
        нечего: при старте движок прочитает свежий файл сам.
        """
        if not self.is_running():
            return
        try:
            from winws_runtime.runtime.system_ops import reload_own_engine_lists_runtime

            reload_own_engine_lists_runtime()
        except Exception as e:
            log(f"Не удалось сообщить winws2 об изменении whitelist: {e}", "DEBUG")

    def _generate_whitelist_file(self) -> bool:
        """Генерирует файл whitelist.txt для winws2 --hostlist-exclude"""
        try:
            # Загружаем whitelist если нужно
            if not self.whitelist:
                self.load_whitelist()

            os.makedirs(self.user_lua_path, exist_ok=True)
            with open(self.whitelist_path, 'w', encoding='utf-8') as f:
                f.write("# Orchestra whitelist - exclude these domains from DPI bypass\n")
                f.write("# System domains (built-in) + User domains (from settings.sqlite3)\n\n")
                for domain in sorted(self.whitelist):
                    f.write(f"{domain}\n")

            system_count = len(DEFAULT_WHITELIST_DOMAINS)
            user_count = len(self.user_whitelist)
            log(f"Сгенерирован whitelist.txt ({system_count} системных + {user_count} пользовательских = {len(self.whitelist)} всего)", "DEBUG")
            return True

        except Exception as e:
            log(f"Ошибка генерации whitelist: {e}", "ERROR")
            return False
