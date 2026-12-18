"""Приговор оркестратора адресу из hosts: десятки стратегий обхода не получили ответа.

Проба адресов hosts (hosts.address_probe) видит у посредника, который принимает соединение, но молчит на
приветствие, только «неизвестно» и оставляет его в hosts: так же выглядит и фильтр провайдера по имени. Оркестратор
знает больше: через обход ушли десятки разных стратегий, и ни одна не получила ответа (событие addr_blocked).
Такой адрес для этого сайта считается мёртвым на шесть часов, потом его снова решает проба (e2e 2026-12-18:
посредник GeoHide 193.233.112.67 держал в hosts wix, amd, avast и ещё 40 сайтов после трёх проверок подряд).

Приговор — на пару «сайт, адрес»: посредник может молчать для одних имён и работать для других. Когда на одном
адресе осуждены три разных сайта, мёртв сам посредник — для всех имён.
"""

from __future__ import annotations

import threading
import time

__all__ = ["condemn", "is_condemned", "clear"]

HOLD_SECONDS = 6 * 3600
WHOLE_ADDRESS_AFTER = 3

_LOCK = threading.Lock()
_VERDICTS: dict[str, dict[str, float]] = {}  # адрес -> {основа имени: до какого времени}


def _base(host: str) -> str:
    parts = [part for part in str(host or "").strip().strip(".").casefold().split(".") if part]
    return ".".join(parts[-2:])


def _key(address: str) -> str:
    return str(address or "").strip().strip("[]").casefold()


def condemn(address: str, host: str, *, now: float | None = None) -> None:
    moment = time.time() if now is None else now
    base = _base(host)
    if not base or not _key(address):
        return
    with _LOCK:
        _VERDICTS.setdefault(_key(address), {})[base] = moment + HOLD_SECONDS


def is_condemned(address: str, host: str, *, now: float | None = None) -> bool:
    moment = time.time() if now is None else now
    with _LOCK:
        found = _VERDICTS.get(_key(address))
        if not found:
            return False
        live = {base: until for base, until in found.items() if until > moment}
        if not live:
            _VERDICTS.pop(_key(address), None)
            return False
        _VERDICTS[_key(address)] = live
        if len(live) >= WHOLE_ADDRESS_AFTER:
            return True
        name = str(host or "").strip().strip(".").casefold()
        return any(name == base or name.endswith("." + base) for base in live)


def clear() -> None:
    with _LOCK:
        _VERDICTS.clear()
