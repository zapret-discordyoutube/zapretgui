"""Свой блок Windows hosts для запасных адресов сайтов, у которых провайдер закрыл адрес.

Оркестратор видит, что на одном адресе сайта не помогает ни одна стратегия (событие ядра
«addr_blocked»): провайдер закрыл сам адрес, а не имя. Тогда программа ищет тому же имени другой
адрес (orchestra.address_fallback) и пишет его сюда на время: браузер идёт на рабочий адрес, а
обход оркестратора работает как обычно. Строка живёт сутки (срок — в комментарии строки), потом
убирается сама: адреса сайтов меняются, и вечная запись сломала бы сайт позже.

Здесь только текст блока и его запись; поиск адреса — в orchestra.address_fallback.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from ipaddress import ip_address

from log.log import log

__all__ = ["BLOCK_BEGIN", "BLOCK_END", "TTL", "apply_watch", "build_hosts_content", "drop_expired", "drop_names", "entries", "set_entry"]

BLOCK_BEGIN = "# >>> zapretgui:address-fallback begin >>>"
BLOCK_END = "# <<< zapretgui:address-fallback end <<<"
TTL = timedelta(hours=24)
_ENTRY = re.compile(r"^\s*(?P<ip>\S+)\s+(?P<name>\S+)\s*(?:#\s*until\s+(?P<until>\S+))?\s*$")


def _valid(ip: str, name: str) -> bool:
    try:
        ip_address(ip)
    except ValueError:
        return False
    return bool(re.fullmatch(r"[a-z0-9.-]+", name or "")) and "." in name


def _split(content: str) -> tuple[list[str], list[str]]:
    outside: list[str] = []
    inside: list[str] = []
    in_block = False
    for line in str(content or "").splitlines():
        if line.strip() == BLOCK_BEGIN:
            in_block = True
            continue
        if in_block and line.strip() == BLOCK_END:
            in_block = False
            continue
        (inside if in_block else outside).append(line)
    return outside, inside


def entries(content: str) -> dict[str, tuple[str, datetime]]:
    """Имя → (адрес, до какого времени) по тексту hosts."""
    _outside, inside = _split(content)
    found: dict[str, tuple[str, datetime]] = {}
    for line in inside:
        match = _ENTRY.match(line)
        if not match:
            continue
        name, ip = match.group("name").lower(), match.group("ip")
        try:
            until = datetime.fromisoformat(match.group("until") or "")
        except ValueError:
            until = datetime.now()
        if _valid(ip, name):
            found[name] = (ip, until)
    return found


def build_hosts_content(content: str, rows: dict[str, tuple[str, datetime]]) -> str:
    """Текст hosts с нашим блоком ровно для ``rows``. Пусто — блока нет. Чужие строки не трогаются."""
    outside, _inside = _split(content)
    while outside and not outside[-1].strip():
        outside.pop()
    lines = list(outside)
    clean = {name: value for name, value in rows.items() if _valid(value[0], name)}
    if clean:
        if lines:
            lines.append("")
        lines.append(BLOCK_BEGIN)
        lines.append("# Запасные адреса сайтов, чей адрес провайдер закрыл. Пишет программа; строка продлевается, пока адрес сайта закрыт, и уходит, когда он открылся.")
        for name in sorted(clean):
            ip, until = clean[name]
            lines.append(f"{ip} {name} # until {until.isoformat(timespec='minutes')}")
        lines.append(BLOCK_END)
    return "\n".join(lines) + "\n" if lines else ""


def _read(read_hosts_file: Callable[[], str | None] | None) -> str | None:
    if read_hosts_file is not None:
        return read_hosts_file()
    from hosts.hosts import safe_read_hosts_file

    return safe_read_hosts_file()


def _write(write_hosts_file: Callable[[str], bool] | None, content: str) -> bool:
    if write_hosts_file is not None:
        return bool(write_hosts_file(content))
    from hosts.hosts import invalidate_hosts_file_cache, safe_write_hosts_file

    ok = bool(safe_write_hosts_file(content))
    if ok:
        invalidate_hosts_file_cache()
    return ok


def _change(change, read_hosts_file, write_hosts_file, now: datetime) -> bool:
    from hosts.commands import hosts_write_lock

    with hosts_write_lock():
        content = _read(read_hosts_file)
        if content is None:
            return False
        before = entries(content)
        after = change({name: value for name, value in before.items() if value[1] > now})
        if after == before:
            return True
        return _write(write_hosts_file, build_hosts_content(content, after))


def set_entry(
    name: str,
    ip: str,
    *,
    now: datetime | None = None,
    read_hosts_file: Callable[[], str | None] | None = None,
    write_hosts_file: Callable[[str], bool] | None = None,
) -> bool:
    """Записать запасной адрес имени на сутки. False — файл не прочитался или не записался."""
    moment = now or datetime.now()
    key = str(name or "").strip().lower()
    if not _valid(ip, key):
        return False

    def change(current):
        current[key] = (ip, moment + TTL)
        return current

    ok = _change(change, read_hosts_file, write_hosts_file, moment)
    if ok:
        log(f"hosts: запасной адрес {key} -> {ip} на сутки", "INFO")
    return ok


def drop_expired(
    *,
    now: datetime | None = None,
    read_hosts_file: Callable[[], str | None] | None = None,
    write_hosts_file: Callable[[str], bool] | None = None,
) -> bool:
    """Убрать строки, чей срок вышел."""
    return _change(lambda current: current, read_hosts_file, write_hosts_file, now or datetime.now())


def drop_names(
    names,
    *,
    now: datetime | None = None,
    read_hosts_file: Callable[[], str | None] | None = None,
    write_hosts_file: Callable[[str], bool] | None = None,
) -> bool:
    """Убрать строки этих имён: их родной адрес работает, запасной не нужен (владелец 2026-12-20: «принцип
    минимальных изменений» — в hosts только то, без чего сайт не открыть)."""
    drop = {str(name or "").strip().lower() for name in names}
    if not drop:
        return True
    return _change(lambda current: {k: v for k, v in current.items() if k not in drop}, read_hosts_file,
                   write_hosts_file, now or datetime.now())


def apply_watch(
    keep: dict[str, str],
    drop,
    *,
    now: datetime | None = None,
    read_hosts_file: Callable[[], str | None] | None = None,
    write_hosts_file: Callable[[str], bool] | None = None,
) -> bool:
    """Итог фоновой проверки (orchestra.fallback_watch) одной записью: имена из keep — на сутки с этим адресом (и
    строки с вышедшим сроком, которые ещё нужны, возвращаются), имена из drop уходят."""
    moment = now or datetime.now()
    gone = {str(name or "").strip().lower() for name in drop}

    def change(current):
        current = {name: value for name, value in current.items() if name not in gone}
        for name, ip in keep.items():
            key = str(name or "").strip().lower()
            if _valid(ip, key):
                current[key] = (ip, moment + TTL)
        return current

    return _change(change, read_hosts_file, write_hosts_file, moment)
