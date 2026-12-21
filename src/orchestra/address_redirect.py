"""Подмена закрытого адреса рабочим прямо в движке, для всех сайтов на нём (владелец 2026-12-19: rt.pornhub.org).

Запасной адрес в hosts помогает только именам, которые программа знает. Браузер, который спрашивает DNS сам (DoH),
имени не сообщает: rt.pornhub.org вёл на закрытый 66.254.114.41, а программа знала только www.pornhub.com. Когда
поиск находит рабочий соседний адрес того же сайта, пара «закрытый → рабочий» запоминается на сутки, и движок
(winws2 redirect.c, переменная WN_REDIRECT) сам отправляет туда пакеты к закрытому адресу, а ответы возвращает
под закрытым. Так открываются все сайты этого адреса, с любым именем. Только IPv4.

Пару пишут два приговора пробы по уровням: «закрыт по IP» (подключение молчит) и «TLS режут целиком» (подключение
принято, а рукопожатие молчит с любым именем, владелец 2026-12-20: 7tv.io 65.109.41.220) — во втором случае только
так, без строки hosts.
"""

from __future__ import annotations

import ipaddress
import json
import os
import time

__all__ = ["TTL_S", "MAX_PAIRS", "load", "add", "active", "env_value", "filter_text"]

TTL_S = 24 * 3600
# пар в движке не больше: каждая добавляет в фильтр WinDivert пять сравнений, а он вмещает около 256 (автоотчёты
# 2026-12-21: 24 пары — «windivert: error opening filter: The parameter is incorrect», оркестратор не запускался; на
# win10 с тем же конфигом 20 пар открывались, 24 — нет). Запас — под свои части фильтра у пользователя.
MAX_PAIRS = 12


def _v4(address: str) -> bool:
    try:
        return ipaddress.ip_address(str(address)).version == 4
    except ValueError:
        return False


def load(path: str) -> dict[str, dict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def add(path: str, bad: str, good: str, *, now: float | None = None) -> bool:
    """Запомнить пару на сутки; True — пара новая или сменился рабочий адрес (движку нужен перезапуск)."""
    if not (_v4(bad) and _v4(good)) or bad == good:
        return False
    moment = time.time() if now is None else now
    data = {k: v for k, v in load(path).items() if float(v.get("until", 0)) > moment}
    fresh = data.get(bad, {}).get("good") != good
    # «verified»: пара записана после пробы по уровням (адрес закрыт по IP). Пары без неё писались по «молчит на много
    # стратегий» и бывали ошибкой — active() их не отдаёт, при следующей записи они уходят из файла (владелец 2026-12-20)
    data = {k: v for k, v in data.items() if v.get("verified")}
    data[bad] = {"good": good, "until": moment + TTL_S, "verified": True}
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        return False
    return fresh


def active(path: str, *, now: float | None = None, limit: int = MAX_PAIRS) -> list[tuple[str, str]]:
    """Действующие пары, самые свежие — не больше limit (их порядок по адресу, чтобы фильтр не менялся зря)."""
    moment = time.time() if now is None else now
    live = [(float(v.get("until", 0)), bad, str(v.get("good"))) for bad, v in load(path).items()
            if float(v.get("until", 0)) > moment and v.get("verified") and _v4(bad) and _v4(str(v.get("good")))]
    newest = sorted(live, reverse=True)[:max(0, int(limit))]
    return sorted((bad, good) for _until, bad, good in newest)


def env_value(pairs: list[tuple[str, str]]) -> str:
    return ";".join(f"{bad}>{good}" for bad, good in pairs)


def filter_text(pairs: list[tuple[str, str]]) -> str:
    """Часть фильтра WinDivert: пакеты к закрытым адресам и все ответы рабочих — целиком, со всеми флагами TCP."""
    parts = [f"ip.DstAddr=={bad} or ip.SrcAddr=={good}" for bad, good in pairs]
    return " or ".join(parts)
