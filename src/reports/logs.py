"""Журналы по поводу: падение, зависание окна, остановка движка, «оркестратор ничего не находит», кнопка и
просьба сервера («error»: у этой группы ошибок ещё нет журналов, см. Service.flush).

Снимок берётся сразу (журнал программы и журнал оркестратора этого запуска), очищается (reports.sanitize) и
сжимается: одинаковые строки подряд — одна строка с «×N». Он лежит в папке отчётов, пока не уйдёт на сервер
по частям; после падения уходит при следующем запуске. Пределы: сам по себе — раз в 6 часов на повод, кнопка —
5 раз в сутки (те же, что у сервера).
"""

from __future__ import annotations

import gzip
import json
import os
import re
import secrets
import time
from collections import Counter
from pathlib import Path

from reports.sanitize import clean

TRIGGERS = ("button", "crash", "freeze", "engine", "stuck", "error")
MAX_TEXT = 3_500_000
AUTO_EVERY_S = 6 * 3600
BUTTON_PER_DAY = 5
NORMAL_PART_TEXT = 160_000
SMALL_PART_TEXT = 20_000
_STAMP = re.compile(r"^\[?\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?\]?\s*")


def compact(text: str) -> str:
    """Повторы подряд (без учёта времени в начале строки) — одной строкой с «×N»."""
    out: list[str] = []
    last_key, repeats = None, 0
    for line in text.splitlines():
        key = _STAMP.sub("", line)
        if key == last_key:
            repeats += 1
            continue
        if repeats:
            out[-1] += f" ×{repeats + 1}"
        out.append(line)
        last_key, repeats = key, 0
    if repeats:
        out[-1] += f" ×{repeats + 1}"
    return "\n".join(out)


# Трассировка пакетов движка (winws2 --debug): строка на каждый пакет и шаг. В журналах с ней она занимала три
# четверти объёма (2026-12-21: 70,8 МБ из 96 МБ в 54 журналах из 300) и вытесняла из снимка события оркестратора.
TRACE_TAIL = 400
_TRACE = (
    ("packet", re.compile(r"^packet: id=")),
    ("ip", re.compile(r"^IP[46]: ")),
    ("tcp/udp", re.compile(r"^(?:TCP|UDP): len=")),
    ("desync", re.compile(r"^(?:dpi desync |desync profile search|client mode desync profile|using cached desync profile|"
                          r"no lua functions in this profile|fixing (?:tcp|udp) checksum)")),
    ("lua", re.compile(r"^(?:LUA: |\* lua '|profile \d+ \([^)]*\) lua )")),
)


def _trace_kind(line: str) -> str:
    """Вид строки отладочного вывода движка; "" — строка самой программы или оркестратора.

    Свои строки программы и оркестратора начинаются с «[» (время или метка), стек ошибки — с «Traceback» или отступа;
    всё остальное в журнале — вывод движка. Шаблоны только подписывают его в сводке."""
    if not line or line[0] in "[ \t#=" or line.startswith("Traceback"):
        return ""
    for kind, pattern in _TRACE:
        if pattern.match(line):
            return kind
    return "other"


def condense_engine_trace(text: str, keep: int = TRACE_TAIL) -> str:
    """Трассировка пакетов: последние keep строк — как есть, более ранние — сводкой на месте каждого отрезка.

    Остальные строки журнала не трогаются: события оркестратора, ошибки и время сохраняются, а в тот же объём
    снимка входит намного больший отрезок работы.
    """
    lines = text.split("\n")
    kinds = [_trace_kind(line) for line in lines]
    total = sum(1 for kind in kinds if kind)
    if total <= keep:
        return text
    cut = total - keep  # столько первых строк трассировки уходит в сводки
    out: list[str] = []
    run: Counter = Counter()
    seen = 0
    for line, kind in zip(lines, kinds):
        if kind and seen < cut:
            seen += 1
            run[kind] += 1
            continue
        if run:
            parts = ", ".join(f"{name} {count}" for name, count in run.most_common())
            out.append(f"[трассировка пакетов движка: {sum(run.values())} строк пропущено — {parts}]")
            run = Counter()
        out.append(line)
    if run:
        parts = ", ".join(f"{name} {count}" for name, count in run.most_common())
        out.append(f"[трассировка пакетов движка: {sum(run.values())} строк пропущено — {parts}]")
    return "\n".join(out)


def _tail(path: Path, limit: int) -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - limit))
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


# оркестратор мог не работать неделями, а его последний журнал уходил с каждым отчётом: в отчётах 23-24.12.2026
# больше половины таких журналов были за прошлые дни, до октября, и старые события принимались за новые
ORCHESTRA_LOG_FRESH_S = 24 * 3600


def _written_within(path: Path, seconds: float, *, now: float | None = None) -> bool:
    """Время берётся у открытого файла: в папке Windows оно отстаёт, пока файл держит открытым сама программа."""
    try:
        with open(path, "rb") as handle:
            written = os.fstat(handle.fileno()).st_mtime
    except OSError:
        return False
    return (time.time() if now is None else now) - written <= seconds


def default_sources() -> list[Path]:
    """Журнал программы этого запуска и журнал оркестратора, если он писался в последние сутки."""
    paths: list[Path] = []
    try:
        from log.log import global_logger

        global_logger.flush_pending()
        paths.append(Path(global_logger.log_file))
    except Exception:
        pass
    try:
        from config.runtime_layout import APPLICATION_PATHS

        orchestra = sorted(Path(APPLICATION_PATHS.logs_dir).glob("orchestra_*.log"), key=lambda p: p.stat().st_mtime)
        if orchestra and _written_within(orchestra[-1], ORCHESTRA_LOG_FRESH_S):
            paths.append(orchestra[-1])
    except Exception:
        pass
    return paths


# поводы, у которых причина могла остаться в прошлом запуске: падение уходит при следующем запуске, а ошибка,
# о которой просит сервер, могла лежать в очереди с прошлого запуска (2026-12-21: «наблюдатель обновления не подал
# признаков жизни» пришёл от новой версии, а в снимке был только её журнал)
PREVIOUS_RUN_TRIGGERS = ("crash", "error")


def previous_program_log() -> Path | None:
    """Журнал программы прошлого запуска: самый свежий zapret_log_*, кроме журнала этого запуска."""
    try:
        from log.log import global_logger

        current = Path(global_logger.log_file)
        logs = sorted((p for p in current.parent.glob("zapret_log_*.txt") if p != current), key=lambda p: p.stat().st_mtime)
        return logs[-1] if logs else None
    except Exception:
        return None


_LOG_VERSION = re.compile(r"\] (\d+\.\d+\.\d+\.\d+)\s*$", re.M)


def version_of_run(log_path: Path | None) -> str:
    """Версия программы, которая вела этот журнал: она стоит в его первых строках («… main] 22.0.1.73»)."""
    if log_path is None:
        return ""
    try:
        with open(log_path, "rb") as handle:
            head = handle.read(4096).decode("utf-8", errors="replace")
    except OSError:
        return ""
    found = _LOG_VERSION.search(head)
    return found.group(1) if found else ""


def own_version() -> str:
    try:
        from config.build_info import APP_VERSION

        return str(APP_VERSION)
    except Exception:
        return ""


class LogUploads:
    def __init__(self, folder: Path, *, clock=time.time, sources=default_sources, previous=previous_program_log) -> None:
        self.folder = folder
        self._clock = clock
        self._sources = sources
        self._previous = previous

    # пределы ---------------------------------------------------------------------------------------------------
    def _limits_path(self) -> Path:
        return self.folder / "limits.json"

    def _limits(self) -> dict:
        try:
            return json.loads(self._limits_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _limit_key(trigger: str, summary: dict | None) -> str:
        """У особого момента (summary["moment"]) свой предел раз в шесть часов: отчёт «после игры обход включился» иначе
        не ушёл бы никогда — предел «engine» уже занял отказ перед ним."""
        moment = str((summary or {}).get("moment") or "")
        return f"{trigger}:{moment}" if moment else trigger

    def allowed(self, trigger: str) -> bool:
        now = self._clock()
        limits = self._limits()
        if trigger == "button":
            return len([t for t in limits.get("button", []) if now - t < 86400]) < BUTTON_PER_DAY
        return now - float(limits.get(trigger, 0)) >= AUTO_EVERY_S

    def _note(self, trigger: str) -> None:
        now = self._clock()
        limits = self._limits()
        if trigger == "button":
            limits["button"] = [t for t in limits.get("button", []) if now - t < 86400] + [now]
        else:
            limits[trigger] = now
        self.folder.mkdir(parents=True, exist_ok=True)
        self._limits_path().write_text(json.dumps(limits), encoding="utf-8")

    # снимок ----------------------------------------------------------------------------------------------------
    def snapshot(self, trigger: str, summary: dict | None = None) -> Path | None:
        limit_key = self._limit_key(trigger, summary)
        if trigger not in TRIGGERS or not self.allowed(limit_key):
            return None
        parts = []
        sources = list(self._sources())
        # Снимок часто уходит уже после обновления, и сервер подписывал его версией отправителя: зависания старых
        # версий приходили как зависания новой (2026-12-22: «22.0.1.75 стояла 18 часов» через час после её выхода).
        run_version = own_version()
        if trigger in PREVIOUS_RUN_TRIGGERS:
            previous = self._previous()
            # у «error» ошибка могла быть и в прошлом запуске, и в этом: в снимке оба журнала, версия не ставится
            run_version = (version_of_run(previous) or run_version) if trigger == "crash" else ""
            if previous is not None and previous not in sources:
                sources.insert(0, previous)
        share = MAX_TEXT // max(1, len(sources))
        for path in sources:
            if path.name.lower().startswith(("orchestra", "winws")):
                # журнал движка: с запасом — сгущённая трассировка занимает доли прежнего, и в снимок входит больше
                # времени работы
                text = compact(clean(condense_engine_trace(_tail(path, share * 6))))[-share:]
            else:
                text = compact(clean(_tail(path, share * 3)))[-share:]
            if text:
                parts.append(f"===== {path.name} =====\n{text}")
        if not parts:
            return None
        self._note(limit_key)
        upload_id = secrets.token_hex(16)
        record = {"upload_id": upload_id, "trigger": trigger, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._clock())),
                  "summary": {**(summary or {}), **({"run_version": run_version} if run_version else {})}, "text": "\n".join(parts), "sent": 0}
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"upload-{upload_id}.json.gz"
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(json.dumps(record, ensure_ascii=False).encode("utf-8")))
        tmp.replace(path)
        return path

    def pending(self) -> list[Path]:
        return sorted(self.folder.glob("upload-*.json.gz"), key=lambda p: p.stat().st_mtime)

    # отправка --------------------------------------------------------------------------------------------------
    def send(self, path: Path, *, install_id: str, app: dict, sender) -> str:
        """Отправить один снимок по частям: «done», «later» (сети нет — потом) или «dropped» (сервер отказал)."""
        try:
            record = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
        except (OSError, ValueError, EOFError):
            path.unlink(missing_ok=True)
            return "dropped"
        from reports.sender import SMALL_PART, encode

        host = sender.host()
        size = SMALL_PART_TEXT if sender.part_limit(host) <= SMALL_PART else NORMAL_PART_TEXT
        text = record["text"]
        chunks = [text[i:i + size] for i in range(0, len(text), size)] or [""]
        sent = int(record.get("sent") or 0)
        for index in range(sent, len(chunks)):
            part = {"schema": 1, "install_id": install_id, "upload_id": record["upload_id"], "part": index + 1,
                    "parts": len(chunks), "final": index + 1 == len(chunks), "trigger": record["trigger"], "app": app,
                    "created": record["created"], "log": chunks[index]}
            if index == 0:
                part["summary"] = record.get("summary") or {}
            answer = sender.post("logs", encode(part))
            if answer.status == 202:
                record["sent"] = index + 1
                continue
            if answer.status is None or answer.status in (429, 500, 502, 503, 504, 507):
                if answer.status == 429 and index == 0:
                    path.unlink(missing_ok=True)  # предел сервера на этот повод: снимок больше не нужен
                    return "dropped"
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(gzip.compress(json.dumps(record, ensure_ascii=False).encode("utf-8")))
                tmp.replace(path)
                return "later"
            path.unlink(missing_ok=True)
            return "dropped"
        path.unlink(missing_ok=True)
        return "done"
