"""«Записать в hosts» из подбора стратегии: закрыт сам адрес сайта, а другой его адрес отвечает с его именем.

Рабочий адрес пишется тем же путём, что у оркестратора (orchestra.address_fallback.apply_fallback): в блок hosts
«Запасные адреса» на сутки, и кэш DNS Windows очищается. Дальше строку ведёт фоновая проверка
(orchestra.fallback_watch): пока родной адрес закрыт, строка продлевается, открылся — уходит.
"""

from __future__ import annotations

__all__ = ["write_working_address"]


def write_working_address(host: str, ip: str, bad: str = "") -> bool:
    """bad — закрытый адрес: фоновая проверка узнаёт по нему, открылся ли сайт снова (fallback_watch.remember_original)."""
    from orchestra.address_fallback import Fallback, apply_fallback

    return apply_fallback(Fallback(str(host), str(bad or ""), str(ip)))
