"""Конфиг нативного оркестратора winws2: пул стратегий собирается из каталогов готовых стратегий.

Нативный оркестратор живёт внутри winws2 (форк zapret2, nfq2/winnative/orch_engine.c). Профиль,
которым он управляет, выглядит так::

    --filter-tcp=443 ...
    --lua-desync=orchestra:key=tls:events="...":db="..."
    --lua-desync=fake:blob=tls_google:strategy=fake_google:stier=r
    --lua-desync=multisplit:pos=1:strategy=multisplit_1:stier=k

Строка ``orchestra`` — точка, где движок выбирает стратегию соединения; каждая строка после неё —
одна стратегия с меткой ``strategy=<id из каталога>`` и уровнем ``stier`` (r recommended,
s stable, k stock, e experimental). Выученное хранится в SQLite по тем же текстовым id, поэтому
порядок и состав каталога можно менять: знания о стратегии не теряются.

Откуда что берётся:

- шапка (фильтры WinDivert, объявления фейков) и профили (фильтры, диапазоны, ``--payload``) —
  из шаблона, сегодня это ``lua/circular-config.txt`` поставки; строка ``circular_quality``
  профиля становится строкой ``orchestra``;
- стратегии профилей tls, http, quic, discord, stun — из каталогов tcp, http80, udp, voice, voice: все записи,
  кроме пометки caution, по уровням r → s → k → e, внутри уровня в порядке каталога;
  одинаковые стратегии под разными id берутся один раз (первая, то есть с более высоким уровнем);
- фейки, которых нет в шаблоне, объявляются из реестра фейков; стратегия с фейком, которого нет
  и в реестре, в пул не попадает и видна в отчёте;
- блок ``--lua-init`` — тот же обязательный блок, что у каждого пресета winws2, плюс заглушка
  ``orchestra``; Lua-файлы старого оркестратора не грузятся.

Составные стратегии (несколько веток ``--payload``) пока пропускаются — их добавит этап S9.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Protocol

from profile.preset_blob_declarations import FakesCatalogLike, declared_blobs, plan_blob_declaration_lines
from profile.winws2_preset_source import WINWS2_LUA_INIT_LINES

# ключ пула (key= строки оркестратора) -> каталог готовых стратегий
# stun shares the voice catalog, like the builtin presets' «--filter-l7=stun,discord»: a call in a browser (WebRTC)
# starts with STUN, not with Discord's IP discovery, and an empty STUN pool let it through with no bypass at all
# (owner 2026-12-18: Discord in Chromium hung on «Проверка маршрута», no stun or discord line in the log)
CATALOG_BY_POOL: Mapping[str, str] = {"tls": "tcp", "http": "http80", "quic": "udp", "discord": "voice", "stun": "voice"}
# пометка каталога -> уровень стратегии; всё прочее (stock, game, без пометки) — k
TIER_BY_LABEL: Mapping[str, str] = {"recommended": "r", "stable": "s", "experimental": "e"}
TIER_ORDER = ("r", "s", "k", "e")
EXCLUDED_LABELS = frozenset({"caution"})
ORCHESTRA_FUNCTION = "orchestra"
# аргументы circular_quality, которые понимает нативный оркестратор (старое имя -> новое)
_ARG_MAP: Mapping[str, str] = {"nld": "nld", "udp_fail_out": "udp_out", "udp_in": "udp_in"}

_BOM = chr(0xFEFF)
_OLD_ORCHESTRATOR_RE = re.compile(r"^--lua-desync=(?:circular|circular_quality)(?::|$)")
_INLINE_OPTION_SPLIT_RE = re.compile(r"(?<=\S)\s+(?=--)")
_TAG_RE = re.compile(r":(?:strategy|stier)=[^:]*")
_NEEDS_QUOTES_RE = re.compile(r"[\s:\"$`'~]")
_LUA_DESYNC = "--lua-desync="


class StrategyEntryLike(Protocol):
    """Запись каталога (profile.strategy_catalog.StrategyEntry): то, что нужно пулу."""

    strategy_id: str
    args: str
    label: str
    is_composite: bool


@dataclass(frozen=True)
class PoolStrategy:
    strategy_id: str
    tier: str
    desyncs: tuple[str, ...]  # значения --lua-desync без имени опции и без меток

    def line(self) -> str:
        tag = f":strategy={self.strategy_id}:stier={self.tier}"
        return " ".join(f"{_LUA_DESYNC}{value}{tag}" for value in self.desyncs)


@dataclass(frozen=True)
class Skipped:
    pool: str
    strategy_id: str
    reason: str


# причины пропуска, которые означают ошибку данных, а не правило отбора
_PROBLEM_PREFIXES = ("фейки", "не стратегия")


@dataclass(frozen=True)
class NativeConfig:
    text: str
    pools: Mapping[str, tuple[PoolStrategy, ...]]
    skipped: tuple[Skipped, ...] = ()

    def problems(self) -> tuple[Skipped, ...]:
        """Стратегии каталога, которые не попали в пул из-за ошибки данных (их надо чинить)."""
        return tuple(item for item in self.skipped if item.reason.startswith(_PROBLEM_PREFIXES))


def lua_arg_value(value: str) -> str:
    """Значение аргумента --lua-desync для файла @config.

    Движок делит аргументы по двоеточию (nfqws.c parse_lua_call; обратная косая черта перед
    двоеточием его экранирует). Файл @config делится на слова как командная строка cygwin
    (winnative/args.c): внутри '...' все символы буквальны, поэтому двоеточие с обратной косой
    доходит до движка как есть, а $ и кавычки внутри не значат ничего. Обратные косые в путях
    заменяются прямыми: Windows понимает оба вида, и //./pipe/имя — тоже канал.
    """
    text = str(value).replace("\\", "/")
    if "," in text or "'" in text:
        raise ValueError(f"запятая или апостроф в значении аргумента оркестратора: {text!r}")
    if not _NEEDS_QUOTES_RE.search(text):
        return text
    escaped = text.replace(":", "\\:")
    return f"'{escaped}'"


def _split_options(line: str) -> list[str]:
    stripped = str(line or "").strip()
    return [part for part in _INLINE_OPTION_SPLIT_RE.split(stripped) if part] if stripped else []


def _desync_values(lines: Iterable[str]) -> tuple[str, ...] | None:
    """Значения --lua-desync строк стратегии; None — в стратегии есть что-то кроме --lua-desync."""
    values: list[str] = []
    for line in lines:
        for option in _split_options(line):
            if not option.startswith(_LUA_DESYNC):
                return None
            values.append(_TAG_RE.sub("", option[len(_LUA_DESYNC):]))
    return tuple(values)


def catalog_pool(
    key: str,
    entries: Mapping[str, StrategyEntryLike] | Iterable[StrategyEntryLike],
    blob_problem: Callable[[tuple[str, ...]], str],
) -> tuple[list[PoolStrategy], list[Skipped]]:
    """Стратегии одного пула из каталога: уровни r → s → k → e, внутри уровня порядок каталога.

    ``blob_problem(desyncs)`` — пустая строка, если фейки стратегии объявлены, иначе причина.
    """
    items = list(entries.values()) if isinstance(entries, Mapping) else list(entries)
    by_tier: dict[str, list[PoolStrategy]] = {tier: [] for tier in TIER_ORDER}
    skipped: list[Skipped] = []
    for entry in items:
        label = str(entry.label or "").strip().lower()
        if label in EXCLUDED_LABELS:
            skipped.append(Skipped(key, entry.strategy_id, label))
            continue
        if entry.is_composite:
            skipped.append(Skipped(key, entry.strategy_id, "составная (этап S9)"))
            continue
        desyncs = _desync_values(str(entry.args or "").splitlines())
        if not desyncs:
            skipped.append(Skipped(key, entry.strategy_id, "не стратегия: нужны только строки --lua-desync"))
            continue
        problem = missing_blob(desyncs) or blob_problem(desyncs)
        if problem:
            skipped.append(Skipped(key, entry.strategy_id, problem))
            continue
        tier = TIER_BY_LABEL.get(label, "k")
        by_tier[tier].append(PoolStrategy(entry.strategy_id, tier, desyncs))

    pool: list[PoolStrategy] = []
    seen: dict[tuple[str, ...], str] = {}
    for tier in TIER_ORDER:
        for strategy in by_tier[tier]:
            first = seen.setdefault(strategy.desyncs, strategy.strategy_id)
            if first != strategy.strategy_id:
                skipped.append(Skipped(key, strategy.strategy_id, f"повтор {first}"))
                continue
            pool.append(strategy)
    return pool, skipped


# функции движка, которым нужен blob= : без него zapret-antidpi.lua отвергает каждый пакет
# («LUA ERROR: fake: 'blob' arg required», шаблон владельца 2026-12-18, fake-r6-all_0f01)
_BLOB_REQUIRED = frozenset({"fake"})


def missing_blob(desyncs: tuple[str, ...]) -> str:
    """Причина отказа, если функции, которой нужен фейк, его не дали; пусто — всё в порядке."""
    for value in desyncs:
        name, *args = value.split(":")
        if name in _BLOB_REQUIRED and not any(arg.startswith("blob=") and arg[5:] for arg in args):
            return f"фейки не заданы: {name} без blob= — движок отверг бы каждый пакет"
    return ""


def _template_strategy(key: str, line: str) -> PoolStrategy | None:
    """Стратегия профиля без каталога: id из содержимого, чтобы порядок строк не путал знания."""
    desyncs = _desync_values([line])
    if not desyncs:
        return None
    digest = hashlib.sha1("\n".join(desyncs).encode("utf-8")).hexdigest()[:4]
    return PoolStrategy(f"{readable_name(desyncs)}_{digest}", "k", desyncs)


_READABLE_ARGS = ("blob", "pos", "repeats", "ip_ttl", "ip_autottl", "fooling", "seqovl", "dir", "payload")


def readable_name(desyncs: tuple[str, ...]) -> str:
    """Имя стратегии без каталога из её содержимого: что делает, а не номер.

    fake:blob=quic_google:repeats=2 + drop -> fake-quic_google-r2+drop
    """
    parts = []
    for value in desyncs:
        name, *args = value.split(":")
        bits = [name]
        for arg in args:
            k, _, v = arg.partition("=")
            if k in _READABLE_ARGS and v:
                bits.append(("r" + v) if k == "repeats" else ("ttl" + v) if k in ("ip_ttl", "ip_autottl") else v)
            elif k in ("badsum", "tcp_md5", "badseq") and not v:
                bits.append(k)
        parts.append("-".join(bits))
    text = "+".join(parts).lower()
    text = re.sub(r"[^a-z0-9_+\-]+", "_", text).strip("_")
    return text[:48].rstrip("_-+") or "strategy"


def _orchestra_line(old_value: str, *, events: str, db: str, extra: Mapping[str, str] | None = None) -> tuple[str, str]:
    parsed = dict(arg.split("=", 1) for arg in old_value.split(":")[1:] if "=" in arg)
    key = parsed.get("key", "").strip() or "tls"
    parts = [f"{ORCHESTRA_FUNCTION}:key={key}"]
    for old, new in _ARG_MAP.items():
        # an argument the program sets itself wins over the template
        if parsed.get(old, "").strip() and new not in (extra or {}):
            parts.append(f"{new}={parsed[old].strip()}")
    if events:
        parts.append(f"events={lua_arg_value(events)}")
    if db:
        parts.append(f"db={lua_arg_value(db)}")
    for name, value in (extra or {}).items():
        if str(value).strip():
            parts.append(f"{name}={lua_arg_value(str(value).strip())}")
    return key, _LUA_DESYNC + ":".join(parts)


# The DNS pool's drop of forged answers (see build_native_config): incoming DNS answers only.
DNS_FORGED_DROP_STRATEGY = "dns_forged_drop"
DNS_FORGED_DROP_LINES = ("--payload=dns_response", f"--lua-desync=drop:payload=all:strategy={DNS_FORGED_DROP_STRATEGY}:stier=k")


ORCHESTRA_LUA_INIT = "--lua-init=orchestra=function()end"


def build_native_config(
    template_text: str,
    catalogs: Mapping[str, Mapping[str, StrategyEntryLike]],
    load_fakes: Callable[[], FakesCatalogLike] | None,
    *,
    events: str = "",
    db: str = "",
    extra_args: Mapping[str, str] | None = None,
    program_rule: tuple[str, tuple[str, ...]] | None = None,
) -> NativeConfig:
    """Текст @config нативного оркестратора.

    ``events`` и ``db`` — файл или канал событий и база выученного; пусто — не задавать;
    ``extra_args`` — ещё аргументы каждой строки orchestra (lock_successes, unlock_fails, skip_pass).
    """
    text = str(template_text or "").replace("\r\n", "\n").lstrip(_BOM)
    declared = declared_blobs(text)
    fakes_cache: list[FakesCatalogLike] = []

    def fakes() -> FakesCatalogLike:
        if not fakes_cache:
            if load_fakes is None:
                raise RuntimeError("реестр фейков не подключён")
            fakes_cache.append(load_fakes())
        return fakes_cache[0]

    extra_blobs: dict[str, str] = {}

    def blob_problem(desyncs: tuple[str, ...]) -> str:
        lines, report = plan_blob_declaration_lines([_LUA_DESYNC + value for value in desyncs], declared, fakes)
        if report.unknown:
            return "фейки не объявлены и нет в реестре: " + ", ".join(report.unknown)
        for line in lines:
            extra_blobs.setdefault(line[len("--blob="):].split(":", 1)[0], line)
        return ""

    sections: list[list[str]] = [[]]
    for raw in text.split("\n"):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped == "--debug" or stripped.startswith("--debug="):
            continue
        if stripped == "--new":
            sections.append([])
        sections[-1].append(stripped)

    pools: dict[str, tuple[PoolStrategy, ...]] = {}
    skipped: list[Skipped] = []
    lines: list[str] = []
    for section in sections:
        index = next((i for i, line in enumerate(section) if _OLD_ORCHESTRATOR_RE.match(line)), None)
        if index is None:
            lines.extend(section)
            continue
        key, orchestra = _orchestra_line(section[index][len(_LUA_DESYNC):], events=events, db=db, extra=extra_args)
        if key in pools:
            raise ValueError(f"два профиля с одним ключом пула: {key}")
        body = [orchestra]
        template_strategies: dict[str, PoolStrategy] = {}
        strategy_started = False
        for line in section[index + 1:]:
            if line.startswith(_LUA_DESYNC):
                strategy_started = True
                strategy = _template_strategy(key, line)
                if strategy is not None:
                    problem = missing_blob(strategy.desyncs) or blob_problem(strategy.desyncs)
                    if problem:
                        skipped.append(Skipped(key, strategy.strategy_id, problem))
                    else:
                        template_strategies.setdefault(strategy.strategy_id, strategy)
                continue
            if strategy_started:
                raise ValueError(f"профиль {key}: строка {line!r} среди стратегий шаблона")
            body.append(line)
        catalog = CATALOG_BY_POOL.get(key)
        if catalog is not None:
            strategies, gaps = catalog_pool(key, catalogs.get(catalog, {}), blob_problem)
            skipped.extend(gaps)
        else:
            strategies = list(template_strategies.values())
        pools[key] = tuple(strategies)
        lines.extend([*section[:index], *body, *(strategy.line() for strategy in strategies)])
        if key == "dns":
            # Not a strategy to choose: the engine throws away with it the NXDOMAIN answers of a DNS server that
            # forges them (winws2 orch_engine dns_packet; owner 2026-12-18, 1.1.1.1 and 8.8.8.8 answered
            # ru.euronews.com and download.torproject.org with NXDOMAIN, the router with addresses).
            lines.extend(DNS_FORGED_DROP_LINES)

    # блок --lua-init: обязательный блок пресетов winws2 + пустая функция orchestra строкой (оркестратор весь на C в движке,
    # движку нужно лишь, чтобы функция существовала; файл lua/orchestra.lua больше не нужен, владелец 2026-12-19)
    first_init = next((i for i, line in enumerate(lines) if line.startswith("--lua-init=")), 0)
    lines = [line for line in lines if not line.startswith("--lua-init=")]
    lines[first_init:first_init] = [*WINWS2_LUA_INIT_LINES, ORCHESTRA_LUA_INIT]
    if extra_blobs:
        after = max((i for i, line in enumerate(lines) if line.startswith("--blob=")), default=first_init + len(WINWS2_LUA_INIT_LINES))
        lines[after + 1:after + 1] = list(extra_blobs.values())
    # which programs the orchestrator handles (program_rule_lines): the rule profiles go before the first profile
    rule = program_rule_lines(*program_rule) if program_rule else ([], [])
    if rule[1]:
        start = next((i for i, line in enumerate(lines) if line.startswith(_PROFILE_START)), len(lines))
        lines[start:start] = [*rule[0], *rule[1]]
    return NativeConfig("\n".join(lines) + "\n", pools, tuple(skipped))


# the first line of the first profile: everything before it is global (--wf-*, --lua-init, --blob, --applist)
_PROFILE_START = ("--filter-", "--hostlist", "--ipset", "--name=", "--lua-desync", "--payload", "--in-range", "--out-range", "--skip", "--template", "--import")
PROGRAMS_OFF, PROGRAMS_ONLY, PROGRAMS_SKIP = "off", "only", "skip"
_RULE_LIST_ONLY, _RULE_LIST_SKIP = "zg_only", "zg_skip"


def program_rule_lines(mode: str, programs) -> tuple[list[str], list[str]]:
    """Which programs the orchestrator handles, the way the preset «Программы» page does it (zapret2 v1.0.9):
    profiles without actions go first and take the connections that must pass untouched.

    - skip: all programs but these; a profile --filter-applist=zg_skip takes their connections;
    - only: only these; --filter-applist=zg_only --filter-applist-neg takes all other programs and
      --filter-app-status=unknown the connections whose program the engine could not tell;
    - off or no programs: nothing (all programs).

    Returns (declaration lines for the global part, profile lines ending with --new).
    """
    names = [str(p).strip() for p in programs or () if str(p).strip()]
    if mode not in (PROGRAMS_ONLY, PROGRAMS_SKIP) or not names:
        return [], []
    list_name = _RULE_LIST_ONLY if mode == PROGRAMS_ONLY else _RULE_LIST_SKIP
    declaration = [f"--applist={list_name}:{','.join(names)}"]
    profiles = ["--name=Программы без обхода", f"--filter-applist={list_name}"]
    if mode == PROGRAMS_ONLY:
        profiles += ["--filter-applist-neg", "--new", "--name=Неузнанные программы", "--filter-app-status=unknown"]
    profiles.append("--new")
    return declaration, profiles


__all__ = [
    "CATALOG_BY_POOL",
    "NativeConfig",
    "PoolStrategy",
    "Skipped",
    "TIER_BY_LABEL",
    "build_native_config",
    "catalog_pool",
    "lua_arg_value",
    "program_rule_lines",
]
