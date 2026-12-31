"""Чужие строки hosts, которые закрывают заблокированные в России сайты (владелец 2026-12-19).

Чужой список «0.0.0.0 имя» (родительский контроль, «антипорно», старый блокировщик) закрывает сайт раньше любого
обхода: Windows отвечает браузеру адресом «никуда», и тот пишет ERR_NAME_NOT_RESOLVED (porno365.plus на ПК владельца:
37 таких строк, а в журнале оркестратора — ни одной строки о сайте). Одного правила, какая из таких строк человеку
не нужна, нет: так же нарочно закрывают рекламу, вирусные адреса и взрослые сайты. Поэтому программа только
сообщает: уведомление при запуске называет сайты из списков заблокированных в России (то, что Zapret и должен
открывать), кнопка «Убрать эти строки» убирает именно эти имена, «Оставить» больше не напоминает про тот же набор.
Строки блоков ZapretGUI и других известных блоков (Telegram Proxy, MAX) не трогаются.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from app_notifications import advisory_notification, notification_action
from utils.hidden_errors import hidden_error

__all__ = [
    "ACTION_KEEP",
    "ACTION_UNBLOCK",
    "Sink",
    "find_sinks",
    "list_matcher",
    "drop_names",
    "notification_for",
    "log_text",
    "scan",
    "unblock",
    "keep",
]

ACTION_UNBLOCK = "hosts_unblock"
ACTION_KEEP = "hosts_unblock_keep"
SINK_ADDRESSES = frozenset({"0.0.0.0", "127.0.0.1", "::", "::1", "0:0:0:0:0:0:0:0", "0:0:0:0:0:0:0:1"})
LOCAL_NAMES = frozenset({"localhost", "localhost.localdomain", "local", "broadcasthost", "ip6-localhost", "ip6-loopback"})
LISTS = ("russia-blacklist.txt", "porn.txt")
NAMES_SHOWN = 8


@dataclass(frozen=True)
class Sink:
    line: int  # с единицы, как в редакторе
    address: str
    name: str


def _blocks():
    from hosts.hosts import _OTHER_BLOCKS

    return _OTHER_BLOCKS


def find_sinks(text: str, wanted: Callable[[str], bool]) -> list[Sink]:
    """Чужие строки «адрес-никуда имя» для имён, которые `wanted` считает нужными, по порядку файла."""
    from hosts.hosts import _parse_hosts_mapping_line

    found: list[Sink] = []
    seen: set[str] = set()
    closing: str | None = None
    for number, line in enumerate(str(text or "").splitlines(), start=1):
        stripped = line.strip()
        if closing is not None:
            if (closing and stripped.startswith(closing)) or (not closing and not stripped):
                closing = None
            continue
        opened = next((end for begin, end in _blocks() if stripped.startswith(begin)), None)
        if opened is not None:
            closing = opened
            continue
        if not stripped or stripped.startswith("#"):
            continue
        parsed = _parse_hosts_mapping_line(line)
        if parsed is None:
            continue
        address, names, _comment = parsed
        if address.strip().casefold() not in SINK_ADDRESSES:
            continue
        for name in names:
            key = name.strip().rstrip(".").casefold()
            if not key or key in LOCAL_NAMES or key in seen or not wanted(key):
                continue
            seen.add(key)
            found.append(Sink(number, address.strip(), key))
    return found


def _read_list(path: Path) -> set[str]:
    names: set[str] = set()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                item = raw.split("#", 1)[0].strip().lstrip("*.").rstrip(".").casefold()
                if item and "." in item and " " not in item:
                    names.add(item)
    except OSError:
        pass
    return names


def list_matcher(list_dirs: Iterable[str | os.PathLike]) -> Callable[[str], bool]:
    """Имя или любой его родитель есть в списках заблокированных сайтов (первая папка, где файл нашёлся)."""
    names: set[str] = set()
    for file_name in LISTS:
        for folder in list_dirs:
            path = Path(folder) / file_name
            if path.is_file():
                names |= _read_list(path)
                break

    def wanted(name: str) -> bool:
        parts = str(name or "").casefold().split(".")
        return any(".".join(parts[i:]) in names for i in range(len(parts) - 1))

    return wanted


def drop_names(text: str, names: Iterable[str]) -> tuple[str, list[str]]:
    """Убирает имена из чужих строк «адрес-никуда …»; в строке на несколько имён остаются остальные.
    Возвращает (новый текст, убранные записи «адрес имя»)."""
    from hosts.hosts import _format_hosts_mapping_line, _parse_hosts_mapping_line

    drop = {str(n).strip().casefold() for n in names if str(n).strip()}
    targets = {sink.line for sink in find_sinks(text, lambda name: name in drop)}
    out: list[str] = []
    removed: list[str] = []
    ending = "\r\n" if "\r\n" in text else "\n"
    for number, line in enumerate(text.splitlines(), start=1):
        if number not in targets:
            out.append(line)
            continue
        address, line_names, comment = _parse_hosts_mapping_line(line)
        rest = [n for n in line_names if n.strip().rstrip(".").casefold() not in drop]
        removed.extend(f"{address} {n}" for n in line_names if n not in rest)
        if rest:
            out.append(_format_hosts_mapping_line(address, rest, comment))
    result = ending.join(out)
    if text.endswith(("\n", "\r")):
        result += ending
    return result, removed


def _signature(sinks: Iterable[Sink]) -> str:
    return hashlib.sha1(",".join(sorted(s.name for s in sinks)).encode()).hexdigest()[:16]


def _names_text(sinks: list[Sink]) -> str:
    names = [s.name for s in sinks]
    shown = ", ".join(names[:NAMES_SHOWN])
    return shown + (f" и ещё {len(names) - NAMES_SHOWN}" if len(names) > NAMES_SHOWN else "")


def log_text(sinks: list[Sink]) -> str:
    if not sinks:
        return ""
    lines = ", ".join(f"{s.line}" for s in sinks[:NAMES_SHOWN])
    return (
        f"hosts: чужие строки закрывают заблокированные сайты ({len(sinks)}): {_names_text(sinks)} — "
        f"адрес «никуда» ({sinks[0].address}), браузер пишет ERR_NAME_NOT_RESOLVED, обход тут не поможет. "
        f"Строки файла hosts: {lines}{'…' if len(sinks) > NAMES_SHOWN else ''}. Их поставила не ZapretGUI"
    )


def notification_for(sinks: list[Sink]) -> dict | None:
    if not sinks:
        return None
    count = len(sinks)
    return advisory_notification(
        level="warning",
        title="Файл hosts закрывает сайты",
        content=(
            f"Строки в файле hosts, поставленные не ZapretGUI, отправляют в «никуда» ({sinks[0].address}) "
            f"{count} заблокированных в России сайт(ов): {_names_text(sinks)}. Пока они там, эти сайты не откроются "
            "(ERR_NAME_NOT_RESOLVED), какой обход ни включай. Если их ставили вы нарочно (родительский контроль), "
            "нажмите «Оставить»."
        ),
        source="hosts.foreign_blocks",
        queue="startup",
        duration=-1,
        buttons=[
            notification_action(ACTION_UNBLOCK, "Убрать эти строки", value=",".join(s.name for s in sinks)),
            notification_action(ACTION_KEEP, "Оставить", value=_signature(sinks)),
        ],
        dedupe_key=f"hosts.foreign_blocks.{_signature(sinks)}",
    )


def _kept_path() -> Path:
    from config.runtime_layout import APPLICATION_PATHS

    return Path(APPLICATION_PATHS.user_dir) / "hosts_foreign_kept.json"


def _kept() -> str:
    try:
        return str(json.loads(_kept_path().read_text(encoding="utf-8")).get("signature") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def keep(signature: str) -> bool:
    """«Оставить»: тот же набор имён больше не показывается (новые имена — снова уведомление)."""
    try:
        path = _kept_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"signature": str(signature or "")}), encoding="utf-8")
        return True
    except OSError:
        return False


def _list_dirs() -> list[str]:
    from lists.core.paths import get_lists_base_dir, get_lists_dir

    return [get_lists_dir(), get_lists_base_dir()]


def scan(*, read: Callable[[], str | None] | None = None, list_dirs: Iterable[str] | None = None) -> list[Sink]:
    if read is None:
        from hosts.hosts import safe_read_hosts_file as read
    text = read() or ""
    if not any(address in text for address in ("0.0.0.0", "127.0.0.1", "::")):
        return []
    return find_sinks(text, list_matcher(_list_dirs() if list_dirs is None else list_dirs))


def startup_notification() -> dict | None:
    """Проверка при запуске (обычный режим и оркестратор): строка журнала и уведомление, если набор новый."""
    from log.log import log

    sinks = scan()
    if not sinks:
        return None
    kept = _kept() == _signature(sinks)
    log(log_text(sinks) + (" (человек решил оставить эти строки)" if kept else ""), "INFO" if kept else "⚠ WARNING")
    return None if kept else notification_for(sinks)


def unblock(names: Iterable[str], *, read=None, write=None, flush=None) -> tuple[bool, str, list]:
    """Кнопка «Убрать эти строки»: только названные имена из чужих строк «адрес-никуда», потом кэш DNS."""
    if read is None or write is None:
        from hosts.hosts import safe_read_hosts_file, safe_write_hosts_file

        read = read or safe_read_hosts_file
        write = write or safe_write_hosts_file
    text = read()
    if text is None:
        return False, "Файл hosts не прочитался.", []
    new_text, removed = drop_names(text, names)
    if not removed:
        return True, "Таких строк в hosts уже нет.", []
    if not write(new_text):
        return False, "Файл hosts не записался: нужен запуск от имени администратора или антивирус его защищает.", []
    try:
        if flush is None:
            from dns.runtime import flush_dns_cache as flush
        flush()
    except Exception:
        hidden_error()
    from log.log import log

    log(f"hosts: по кнопке убраны чужие строки ({len(removed)}): {', '.join(removed[:NAMES_SHOWN])}", "INFO")
    return True, f"Убрано строк: {len(removed)}. Кэш DNS очищен — откройте сайт ещё раз.", []
