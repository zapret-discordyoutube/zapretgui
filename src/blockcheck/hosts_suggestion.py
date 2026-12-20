"""«Записать в hosts» из подбора стратегии: закрыт сам адрес сайта, а другой его адрес отвечает с его именем.

Рабочий адрес пишется тем же путём, что у оркестратора (orchestra.address_fallback.apply_fallback): в блок hosts
«Запасные адреса» на сутки, и кэш DNS Windows очищается. Через сутки строка уходит сама; при каждом запуске
оркестратора ненужные строки блока убираются (address_fallback.needless_entries).
"""

from __future__ import annotations

__all__ = ["write_working_address"]


def write_working_address(host: str, ip: str) -> bool:
    from orchestra.address_fallback import Fallback, apply_fallback

    return apply_fallback(Fallback(str(host), "", str(ip)))
