"""Перенос знаний старого оркестратора (settings.sqlite3) в базу встроенного.

Старый оркестратор хранил закрепления, запреты и историю по НОМЕРУ стратегии: номер —
позиция строки в профиле lua/circular-config.txt. Новый хранит id стратегии из каталога.
Номер переводится в id так: строка с этим номером в шаблоне -> её значения --lua-desync
-> стратегия нового пула с теми же значениями. Номера, у которых нет такой стратегии
(или которые в профиле были сразу у нескольких групп --payload), не переносятся.
Перенос идёт один раз, до первого запуска, и только в пустую базу.
"""

from __future__ import annotations

import re
import time

from log.log import log

from orchestra.defaults import ASKEY_ALL
from orchestra.native_store import normalize_host

_TAG_RE = re.compile(r":(?:strategy|stier)=[^:\s]*")
_NUM_RE = re.compile(r":strategy=(\d+)")
_OLD_ORCHESTRATOR_RE = re.compile(r"^--lua-desync=(?:circular|circular_quality)(?::|$)")
_SPLIT_RE = re.compile(r"(?<=\S)\s+(?=--)")
_FLAG_KEY = "native_migrated"
# Группы, которых у старого оркестратора не было. На незнакомое имя хранилище настроек отвечает группой «tls», и закрепления
# сайтов копировались сюда под теми же номерами, то есть на чужие стратегии (проверка перехода с 22.0.0.1 на win10, 29.12.2026)
_NEW_POOLS = frozenset({"tcp_other"})
# Строки шаблона, появившиеся уже после старого оркестратора (последний его выпуск — Stable
# 22.0.0.1). У него их не было, поэтому в счёт номеров они не идут: иначе всё, что стоит
# ниже, сдвигается, и закрепление человека попадает на соседнюю стратегию.
_ADDED_LATER = frozenset({
    "--lua-desync=fake:blob=quic_google:ip_autottl=-2,3-20:ip6_autottl=-2,3-20:repeats=10:payload=all:out_range=-d8",
})


def _desyncs(line: str) -> tuple[str, ...]:
    values = []
    for option in _SPLIT_RE.split(line.strip()):
        if option.startswith("--lua-desync="):
            values.append(_TAG_RE.sub("", option[len("--lua-desync="):]))
    return tuple(values)


def old_numbers(template_text: str) -> dict[str, dict[int, tuple[str, ...]]]:
    """{askey: {номер: значения --lua-desync}} по нумерации старого оркестратора."""
    from utils.circular_strategy_numbering import renumber_circular_strategies

    kept = [line for line in template_text.replace("\r\n", "\n").split("\n") if _TAG_RE.sub("", line.strip()) not in _ADDED_LATER]
    text = renumber_circular_strategies("\n".join(kept))
    result: dict[str, dict[int, tuple[str, ...]]] = {}
    lines_by_number: dict[int, list[tuple[str, ...]]] = {}
    key = None

    def close():
        if key is not None:
            result[key] = {n: lines[0] for n, lines in lines_by_number.items() if len(lines) == 1}

    for raw in text.split("\n"):
        line = raw.strip()
        if line == "--new":
            close()
            key, lines_by_number = None, {}
            continue
        if _OLD_ORCHESTRATOR_RE.match(line):
            args = dict(a.split("=", 1) for a in line[len("--lua-desync="):].split(":")[1:] if "=" in a)
            key = args.get("key", "tls").strip() or "tls"
            continue
        match = _NUM_RE.search(line)
        if key is not None and match:
            lines_by_number.setdefault(int(match.group(1)), []).append(_desyncs(line))
    close()
    return result


def number_to_id_map(template_text: str, pools) -> dict[str, dict[int, str]]:
    by_desyncs = {key: {s.desyncs: s.strategy_id for s in pool} for key, pool in pools.items()}
    result: dict[str, dict[int, str]] = {}
    for key, numbers in old_numbers(template_text).items():
        known = by_desyncs.get(key, {})
        result[key] = {n: known[d] for n, d in numbers.items() if d in known}
    return result


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def migrate_old_settings(runner) -> int:
    """Переносит старые знания один раз. Возвращает число перенесённых записей."""
    from settings.store import (
        get_orchestra_history,
        get_orchestra_locked_map,
        get_orchestra_settings,
        get_orchestra_user_blocked,
        get_orchestra_user_locked,
        set_orchestra_settings,
    )

    if get_orchestra_settings().get(_FLAG_KEY):
        return 0
    store = runner.store
    if not store.is_empty():
        set_orchestra_settings({_FLAG_KEY: True})
        return 0

    old = {key: (get_orchestra_locked_map(key) or {}, set(get_orchestra_user_locked(key) or []), get_orchestra_user_blocked(key) or {})
           for key in ASKEY_ALL if key not in _NEW_POOLS}
    history = get_orchestra_history() or {}
    if not history and not any(locked or user or blocked for locked, user, blocked in old.values()):
        set_orchestra_settings({_FLAG_KEY: True})
        return 0

    with open(runner.config_path, "r", encoding="utf-8", errors="replace") as f:
        template = f.read()
    config = runner.build_config(write_files=False)
    ids = number_to_id_map(template, config.pools)
    now = time.time()
    statements: list[tuple[str, tuple]] = []
    moved = 0
    for key, (locked, user, blocked) in old.items():
        mapping = ids.get(key, {})
        for host, number in locked.items():
            sid = mapping.get(_int(number))
            host = normalize_host(host)
            if not sid or not host:
                continue
            table = "user_lock" if host in user else "host_lock"
            if table == "user_lock":
                statements.append(("INSERT OR REPLACE INTO user_lock VALUES(?, ?, ?)", (key, host, sid)))
            else:
                statements.append(("INSERT OR REPLACE INTO host_lock VALUES(?, ?, ?, ?)", (key, host, sid, now)))
            moved += 1
        for host, numbers in blocked.items():
            for number in numbers or []:
                sid = mapping.get(_int(number))
                if sid:
                    statements.append(("INSERT OR IGNORE INTO user_block VALUES(?, ?, ?)", (key, normalize_host(host), sid)))
                    moved += 1
    # the history had no protocol : it was the history of the site, nearly always TLS
    tls = ids.get("tls", {})
    for host, strategies in history.items():
        host = normalize_host(host)
        if not host or not isinstance(strategies, dict):
            continue
        for number, entry in strategies.items():
            sid = tls.get(_int(number))
            if not sid or not isinstance(entry, dict):
                continue
            ok, fail = _int(entry.get("successes")), _int(entry.get("failures"))
            if ok or fail:
                statements.append(("INSERT OR REPLACE INTO host_stat(pool, host, id, ok, fail, t) VALUES('tls', ?, ?, ?, ?, ?)", (host, sid, float(ok), float(fail), now)))
                moved += 1
    if statements:
        store._write(*statements)
    set_orchestra_settings({_FLAG_KEY: True})
    known = sum(len(locked) + sum(len(n or []) for n in blocked.values()) for locked, _user, blocked in old.values())
    known += sum(len(s) for s in history.values() if isinstance(s, dict))
    log(f"Знания старого оркестратора перенесены: {moved} записей из {known}; у остальных стратегии в новом наборе нет, "
        "для этих сайтов она подберётся заново", "INFO")
    return moved
