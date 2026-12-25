"""Системные библиотеки, взятые один раз.

``ctypes.WinDLL("kernel32")`` каждый раз просит Windows загрузить библиотеку. Обычно это мгновенно, но пока антивирус
проверяет какой-нибудь файл программы, загрузчик Windows занят, и просьба ждёт вместе со всеми. Сторож зависаний просил
так дважды в секунду, вставал сам и писал «стояла вся программа», не видя, кто её держит (отчёты 22.0.1.98–107).
"""

from __future__ import annotations

import ctypes
import functools


@functools.lru_cache(maxsize=None)
def library(owner: str, name: str):
    """Своя копия на каждый модуль: прототипы функций у модулей разные. Не Windows — AttributeError, как и у ctypes."""
    return ctypes.WinDLL(name, use_last_error=True)


__all__ = ["library"]
