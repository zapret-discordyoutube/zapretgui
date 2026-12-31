"""Вход пакета автоотчётов для остальной программы.

Пока reports.public.start() не вызван (тесты, запуск из исходников, выключенный переключатель), все функции
ничего не делают. Работа идёт в одном фоновом потоке «reports»: раз в полминуты он закрывает окна сбора,
отправляет очередь, снимки журналов и раз в 6 часов забирает подсказки стратегий.
"""

from __future__ import annotations

import platform
import re
import threading
import time
from pathlib import Path

from log.log import log

TICK_S = 30
HINTS_EVERY_S = 6 * 3600
RETRY_S = 300
SOON_S = 6          # новая ошибка уходит через столько секунд: за это время в журнал ложатся и строки после неё
SOON_GAP_S = 20     # и не чаще: у сервера предел 30 пачек за 10 минут с одной установки
BATCH_EVENTS = 400

_service = None
_guard = threading.Lock()


def enabled() -> bool:
    try:
        from settings.store import get_reports_enabled

        return bool(get_reports_enabled())
    except Exception:
        return True


def set_enabled(value: bool) -> None:
    from settings.store import set_reports_enabled

    set_reports_enabled(bool(value))
    if value:
        start()
    else:
        stop()
        _ask_windows_for_dumps(False)


def _may_run() -> bool:
    import os

    from config.runtime_layout import is_packaged_runtime

    if os.environ.get("ZAPRET_REPORTS") == "0":
        return False
    return enabled() and (is_packaged_runtime() or os.environ.get("ZAPRET_REPORTS") == "1")


class Service:
    def __init__(self, folder: Path, *, sender=None, clock=time.time, sources=None) -> None:
        from reports.collector import Collector
        from reports.identity import install_id, short_code
        from reports.logs import LogUploads, default_sources
        from reports.queue import DiskQueue
        from reports.sender import Sender

        self.folder = folder
        self.clock = clock
        self.install_id = install_id(folder)
        self.code = short_code(self.install_id)
        self.collector = Collector(clock=clock)
        self.queue = DiskQueue(folder / "queue.jsonl", clock=clock)
        self.sender = sender or Sender(folder / "sender.json", clock=clock)
        self.uploads = LogUploads(folder / "uploads", clock=clock, sources=sources or default_sources)
        self.app = _app_info()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._log_requests: list[tuple[str, dict]] = []
        self._lock = threading.Lock()
        self._soon = False
        self._antivirus_told = False
        self._stepped_at = 0.0
        self._next_send = 0.0
        self._next_hints = 0.0
        self._batch = BATCH_EVENTS
        self._thread: threading.Thread | None = None

    # из любых потоков ------------------------------------------------------------------------------------------
    def wake(self) -> None:
        self._wake.set()

    def send_soon(self) -> None:
        """Новая ошибка или предупреждение: не ждать очередного шага."""
        self._soon = True
        self._wake.set()

    def request_log(self, trigger: str, summary: dict | None = None) -> None:
        from reports.sanitize import clean_value

        summary = clean_value(dict(summary or {}))
        with self._lock:
            if all(t != trigger for t, _s in self._log_requests):
                self._log_requests.append((trigger, summary or {}))
        self.wake()

    # поток -----------------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="reports", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        try:
            self._take_hidden_errors(everything=True)
            self.queue.append(self._with_context(self.collector.take(force=True)))
        except Exception:
            pass

    def _previous_crash(self) -> None:
        from config.runtime_layout import APPLICATION_PATHS
        from reports.previous_crash import find, frames

        _ask_windows_for_dumps()
        summary = find(Path(APPLICATION_PATHS.crash_logs_dir) / "faulthandler.log")
        if summary:
            what = f"{summary['code']} {summary['module']}".strip() or str(summary["trace"][0])
            self.collector.add_error("NativeCrash", what, frames(summary))
            self.request_log("crash", summary)

    def _run(self) -> None:
        self.collector.add(_session_event())
        try:
            self._previous_crash()
        except Exception as e:
            log(f"Автоотчёты: проверка прошлого запуска не удалась: {e}", "DEBUG")
        while not self._stop.is_set():
            try:
                self.step()
            except Exception as e:  # отчёты не должны мешать программе
                log(f"Автоотчёты: шаг не удался: {e}", "DEBUG")
            self._wake.wait(TICK_S)
            self._wake.clear()
            if not self._antivirus_told and not self._stop.is_set():
                self._antivirus_told = True  # после первого шага: запуск программы этим не задерживается
                _tell_antivirus()
            if self._soon:
                self._soon = False
                self._stop.wait(max(SOON_S, SOON_GAP_S - (self.clock() - self._stepped_at)))

    def _with_context(self, rows: list[dict]) -> list[dict]:
        """К первой за запуск ошибке каждого вида — строки журнала вокруг неё. К каждой строке — версия, которая её написала:
        очередь переживает обновление, и строки прежней версии уходили на сервер под номером новой («вернулась в .105»).
        До 22.0.1.144 версию несли только ошибки: 16 из 18 остановок окна на плашках в отчётах .144 были прощальными минутами
        22.0.1.143, и исправленное выглядело неисправленным."""
        for row in rows:
            row["v"] = self.app.get("version", "")
        fresh = [row for row in rows if row.pop("fresh", False)]
        if fresh:
            from log.log import global_logger
            from reports.issues import context_of

            global_logger.flush_pending()
            journal = global_logger.recent_text()
            for row in fresh:
                around = context_of(row["message"], journal)
                if around:
                    row["around"] = around
        return rows

    def _take_hidden_errors(self, *, everything: bool = False) -> None:
        """Ошибки, которые программа обошла молча: новые — сразу, повторы — одним числом при выходе."""
        from reports.features import reason_of
        from utils import hidden_errors

        for place, kind, text, count in hidden_errors.take(everything=everything):
            # имя на сервере — 64 знака, буквы, цифры и «._» между ними; у места важен конец: модуль и функция
            name = re.sub(r"[<>]", "", place)[-64:].lstrip("._")
            _add_feature(self, "hidden", name, kind.replace(" ", "_"), {"reason": reason_of(text)}, times=count)

    def step(self) -> None:
        now = self._stepped_at = self.clock()
        self._take_hidden_errors()
        if self.collector.stuck():
            self.request_log("stuck", {"hosts": self.collector.stuck_hosts()})
        self.queue.append(self._with_context(self.collector.take()))
        self._snapshot_requested_logs()
        if now < self._next_send:
            return
        if not self.flush():
            self._next_send = now + RETRY_S
            return
        self._snapshot_requested_logs()  # the server may have asked for a log in its answer to this batch
        for path in self.uploads.pending():
            if self.uploads.send(path, install_id=self.install_id, app=self.app, sender=self.sender) == "later":
                self._next_send = now + RETRY_S
                return
        if now >= self._next_hints:
            from reports.hints import refresh

            result = refresh(self.sender)
            self._next_hints = now + (HINTS_EVERY_S if result != "failed" else RETRY_S * 6)

    def _snapshot_requested_logs(self) -> None:
        with self._lock:
            requests, self._log_requests = self._log_requests, []
        for trigger, summary in requests:
            self.uploads.snapshot(trigger, summary)

    def flush(self) -> bool:
        """Отправить очередь. False — сеть или сервер не принимают сейчас (повтор через 5 минут)."""
        from reports.sender import encode

        while True:
            events = self.queue.peek(self._batch)
            if not events:
                return True
            limit = self.sender.part_limit(self.sender.host())
            body = encode(self._payload(events))
            while len(body) > limit and len(events) > 1:
                events = events[: len(events) // 2]
                body = encode(self._payload(events))
            answer = self.sender.post("events", body)
            if answer.status == 202:
                self.queue.drop(len(events))
                self._batch = BATCH_EVENTS
                self._answer_log_request(answer.body)
                continue
            if answer.status in (400, 413):
                # сервер не принял пачку: делится пополам, пока плохая строка не останется одна (её — выбросить)
                if len(events) == 1:
                    self.queue.drop(1)
                else:
                    self._batch = max(1, len(events) // 2)
                continue
            if answer.status == 429 and answer.retry_after:
                self._next_send = self.clock() + min(answer.retry_after, 3600)
            return False

    def _answer_log_request(self, body: dict) -> None:
        """Сервер просит журнал: у группы ошибок из этой пачки журналов ещё нет. Снимок берётся сразу, пока ошибка
        в нём есть; предел тот же, что у других поводов (раз в 6 часов)."""
        want = body.get("want_log") if isinstance(body, dict) else None
        if not isinstance(want, dict) or want.get("trigger") != "error":
            return
        sig = str(want.get("sig") or "")
        if len(sig) == 16 and all(ch in "0123456789abcdef" for ch in sig):
            self.request_log("error", {"sig": sig, "by": "server"})

    def _payload(self, events: list[dict]) -> dict:
        return {"schema": 1, "install_id": self.install_id, "app": self.app, "sent_at": int(self.clock()), "events": events}


def _ask_windows_for_dumps(wanted: bool = True) -> None:
    """Со следующего падения Windows оставит снимок: по нему видно, какой модуль виноват (reports.minidump).

    Только для собранной программы: из исходников это был бы python.exe, то есть все программы на Python сразу.
    """
    import sys

    from config.runtime_layout import is_packaged_runtime

    if sys.platform != "win32" or not is_packaged_runtime():
        return
    try:
        from platforms.windows import crash_dumps

        (crash_dumps.enable if wanted else crash_dumps.disable)((crash_dumps.program_name(),))
    except Exception as e:
        log(f"Снимки падений не {'включены' if wanted else 'выключены'}: {type(e).__name__}: {e}", "INFO")


def _app_info() -> dict:
    try:
        from config.build_info import APP_VERSION, CHANNEL
    except Exception:
        APP_VERSION, CHANNEL = "", ""
    return {"version": str(APP_VERSION), "channel": str(CHANNEL), "platform": platform.system().lower(),
            "os": platform.release(), "build": platform.version()[:40]}


def _tell_antivirus() -> None:
    """Какой антивирус стоит у всех, а не только у тех, чью программу придержали: 26.12.2026 из 25 таких людей у девяти был
    Kaspersky, и сказать, много это или мало, было не с чем сравнить."""
    from log.pause_facts import antivirus_name

    submit_feature("startup", "antivirus", antivirus=antivirus_name())


def _session_event() -> dict:
    event = {"kind": "session"}
    try:
        from settings.dpi.commands import get_launch_method

        event["method"] = str(get_launch_method() or "")
    except Exception:
        pass
    event["mode"] = "orchestra" if "orchestra" in event.get("method", "") else event.get("method", "")
    return event


# ---------------------------------------------------------------------------------------------------------------------
# функции для остальной программы (ничего не делают, пока служба не запущена)


def start() -> None:
    global _service
    with _guard:
        if _service is not None or not _may_run():
            return
        try:
            from reports.identity import reports_dir

            _service = Service(reports_dir())
            _service.start()
            from utils.exit_steps import register_exit_step

            register_exit_step("автоотчёты: сохранить несобранное", stop)
            log(f"Автоотчёты включены, код установки {_service.code}", "INFO")
        except Exception as e:
            _service = None
            log(f"Автоотчёты не запущены: {e}", "DEBUG")


def stop() -> None:
    global _service
    with _guard:
        service, _service = _service, None
    if service is not None:
        service.stop()


def install_code() -> str:
    """Код установки для экрана — и когда отправка выключена (по нему находятся присланные журналы)."""
    if _service is not None:
        return _service.code
    try:
        from reports.identity import install_id, reports_dir, short_code

        return short_code(install_id(reports_dir()))
    except Exception:
        return ""


def submit_engine_event(event: dict) -> None:
    service = _service
    if service is not None:
        service.collector.add_engine_event(event)


def submit_exception(exc_type, exc_value, exc_tb) -> None:
    service = _service
    if service is None:
        return
    from reports.collector import frames_of
    from reports.sanitize import clean

    name = getattr(exc_type, "__name__", "Exception")
    service.collector.add_error(name, clean(str(exc_value)), frames_of(exc_tb))
    service.request_log("crash", {"error": name})


def submit_log_issue(level: str, message: str, place: str = "") -> None:
    """Строка журнала WARNING, ERROR или CRITICAL: в базу отчётов, первая за запуск — через несколько секунд."""
    service = _service
    if service is None or getattr(_reentry, "on", False):
        return
    _reentry.on = True
    try:
        from reports.issues import place_of_caller, severity
        from reports.sanitize import clean

        kind = severity(level)
        if kind and service.collector.add_log_error(kind, clean(str(message)), place or place_of_caller()):
            service.send_soon()
    finally:
        _reentry.on = False


def submit_engine_line(engine: str, line: str) -> None:
    """Жалоба самого движка обхода (ошибка Lua, отказ драйвера): раньше она оставалась только в журнале сеанса."""
    service = _service
    if service is None:
        return
    from reports.issues import pattern_of
    from reports.sanitize import clean

    text = clean(str(line))
    if service.collector.add_error("engine.error", text, [engine, pattern_of(text)]):
        service.send_soon()


_FEATURE_FIELDS = 8
_FEATURE_VALUE = 80


def submit_feature(area: str, name: str, result: str = "", *, ms: float = 0.0, **fields) -> None:
    """Событие любой части программы — пресеты, hosts, DNS, Telegram Proxy: что случилось и чем кончилось.

    Одинаковые события за 10 минут складываются в одну строку со счётчиком; ms — длительность (медиана за окно).
    Поля — несколько коротких значений (имя пресета, причина, сервис); текст очищается (reports.sanitize) и режется до
    80 знаков, числа в причинах лучше заменять заранее, иначе одна причина разойдётся на много строк.
    """
    service = _service
    if service is not None:
        _add_feature(service, area, name, result, fields, ms=ms)


def _add_feature(service, area: str, name: str, result: str, fields: dict, *, ms: float = 0.0, times: int = 1) -> None:
    from reports.sanitize import clean

    clean_fields = {}
    for key, value in list(fields.items())[:_FEATURE_FIELDS]:
        if value is None or value == "":
            continue
        clean_fields[str(key)] = value if isinstance(value, (bool, int, float)) else clean(str(value))[:_FEATURE_VALUE]
    service.collector.add_feature(str(area), str(name), str(result or ""), clean_fields, float(ms or 0), times=times)


def submit_scan(target: str, proto: str, outcome: str, strategy: str = "", tries: int = 0, seconds: float = 0.0) -> None:
    service = _service
    if service is not None:
        service.collector.add({"kind": "scan", "target": str(target or "").lower(), "proto": proto, "outcome": outcome,
                               "strategy": strategy, "tries": int(tries or 0), "seconds": round(float(seconds or 0), 1)})


def submit_address(host: str, ip: str, verdict: str, action: str = "") -> None:
    service = _service
    if service is not None:
        service.collector.add({"kind": "address", "host": str(host or "").lower(), "ip": str(ip or ""), "verdict": verdict,
                               "action": action})


def request_log_upload(trigger: str, summary: dict | None = None) -> None:
    """Снять журнал и отправить (повод: crash, freeze, engine, stuck, button)."""
    service = _service
    if service is not None:
        service.request_log(trigger, summary)


def send_log_now(on_done) -> None:
    """Кнопка «Отправить журнал»: снимок и отправка сразу, в своём потоке; работает и при выключенной автоотправке
    (человек нажал сам). on_done(итог, код) зовётся из того потока: «done», «later», «dropped» или «limit»."""

    def run() -> None:
        result, code = "later", ""
        try:
            from reports.identity import reports_dir

            service = _service or Service(reports_dir())
            code = service.code
            path = service.uploads.snapshot("button", {"by": "button"})
            result = "limit" if path is None else service.uploads.send(
                path, install_id=service.install_id, app=service.app, sender=service.sender)
        except Exception as e:
            log(f"Автоотчёты: журнал по кнопке не отправлен: {e}", "WARNING")
        try:
            on_done(result, code)
        except Exception:
            pass

    threading.Thread(target=run, name="reports-button", daemon=True).start()


_reentry = threading.local()

__all__ = [
    "enabled", "install_code", "request_log_upload", "send_log_now", "set_enabled", "start", "stop", "submit_address",
    "submit_engine_event", "submit_exception", "submit_feature", "submit_engine_line", "submit_log_issue", "submit_scan",
]
