"""Работающая защита игр от читов — по службам и драйверам, которые она ставит в Windows.

Отчёты 22.0.1.85 (2026-12-23): у всех пяти человек с отказом «на объект ссылаются другие объекты» (0x8032000A) в эту минуту
работал Easy Anti-Cheat, наших объектов в Windows не было, а отказ получал любой сетевой фильтр, даже пустой. Фильтры,
открытые раньше, при этом работают дальше: у 13 из 24 человек обход в том же журнале сначала работал, а отказ пришёл при
следующем запуске, чаще всего после обновления программы посреди игры. Отсюда правило: пока такая защита работает,
работающий обход не закрываем (updater.busy, перезапуски), а после отказа ждём её конца (runtime.protection_wait).
Отказ бывает не всегда: на Windows 10 не было ни одного, а на Windows 11 у двух из восьми человек обход запустился и при
работающем Easy Anti-Cheat (отчёты 22.0.1.86–87). Поэтому наличие службы — только повод спросить саму Windows, примет ли
она фильтр (``filter_refused``), и откладывать перезапуск, только если не примет.
С другими защитами отказ не связан: при Riot Vanguard фильтры открываются, а FACEIT и Vanguard работают с включения
компьютера, ждать их конца нельзя. Игру и её защиту программа не трогает.
"""

from __future__ import annotations

import sys
import time
from utils.hidden_errors import hidden_error

# имя службы или драйвера -> как эту защиту знает человек
_SERVICES = (
    ("vgk", "Riot Vanguard"),
    ("vgc", "Riot Vanguard"),
    ("EasyAntiCheat", "Easy Anti-Cheat"),
    ("EasyAntiCheatSys", "Easy Anti-Cheat"),
    ("EasyAntiCheat_EOS", "Easy Anti-Cheat"),
    ("EasyAntiCheat_EOSSys", "Easy Anti-Cheat"),
    ("BEDaisy", "BattlEye"),
    ("BEService", "BattlEye"),
    ("FACEIT", "FACEIT"),
    ("FACEITService", "FACEIT"),
    ("npggsvc", "nProtect GameGuard"),
    ("EAAntiCheat", "EA Javelin"),
    ("EAAntiCheatService", "EA Javelin"),
    ("atvi-randgrid_sr", "Ricochet (Call of Duty)"),
    ("ACE-BASE", "Tencent ACE"),
    ("ACE-GAME", "Tencent ACE"),
    ("mhyprot2", "защита игр HoYoverse"),
    ("mhyprot3", "защита игр HoYoverse"),
    ("HoYoProtect", "защита игр HoYoverse"),
    ("xhunter1", "XIGNCODE3"),
)


# защиты, при которых Windows не принимает новые фильтры; работают, только пока открыта игра
_REFUSING = ("Easy Anti-Cheat",)
_REFUSING_CACHE_S = 3.0
_WINDOWS_11_BUILD = 22000
_refusing_seen: tuple[float, str] = (0.0, "")

# коды отказа 0x8032000A в текстах ошибок запуска
FILTER_REFUSED_CODE = 0x8032000A
_REFUSED_MARKS = ("0x8032000a", str(FILTER_REFUSED_CODE))


def running_game_protection() -> list[str]:
    """Названия защит, служба или драйвер которых работает прямо сейчас. Пусто — нет ни одной или узнать не удалось."""
    from winws_runtime.engine import winapi

    found: list[str] = []
    for service, title in _SERVICES:
        if title in found:
            continue
        try:
            info = winapi.query_service(service)
        except Exception:
            hidden_error()
            continue
        if info is not None and info.state == winapi.SERVICE_RUNNING:
            found.append(title)
    return found


def _may_refuse() -> bool:
    return sys.platform == "win32" and sys.getwindowsversion().build >= _WINDOWS_11_BUILD


def filter_refused() -> bool | None:
    """Откажет ли Windows новому фильтру прямо сейчас: открывает на миг фильтр WinDivert. None — узнать не удалось.

    Другой код (драйвер не загружен — 1060, нет прав — 5) про фильтр ничего не говорит, поэтому это тоже «не узнали».
    """
    from winws_runtime.runtime.system_ops import probe_new_filter_error

    error = probe_new_filter_error()
    if error == 0:
        return False
    return True if error is not None and error & 0xFFFFFFFF == FILTER_REFUSED_CODE else None


def suspected_protection() -> str:
    """Работает защита, при которой Windows 11 может отказать новым фильтрам. Отказывает ли сейчас, не проверяется."""
    if not _may_refuse():
        return ""
    return next((name for name in running_game_protection() if name in _REFUSING), "")


def refusing_protection() -> str:
    """Название работающей защиты, при которой новый движок не запустится; пусто — такой нет. Ответ помнится 3 с."""
    global _refusing_seen
    if not _may_refuse():
        return ""
    now = time.monotonic()
    checked_at, title = _refusing_seen
    if checked_at and now - checked_at < _REFUSING_CACHE_S:
        return title
    title = suspected_protection()
    if title and filter_refused() is False:
        title = ""
    _refusing_seen = (now, title)
    return title


def is_filter_refusal(message: str) -> bool:
    """Ошибка запуска — это отказ Windows принять фильтры (0x8032000A)."""
    text = str(message or "").lower()
    return any(mark in text for mark in _REFUSED_MARKS)


def keeps_running_text(protection: str, what: str) -> str:
    """Почему изменение ждёт: ``what`` — что будет после игры, например «Новый пресет применится сам»."""
    return (
        f"Открыта игра с защитой {protection}: пока она работает, Windows не принимает новые фильтры. "
        f"Обход продолжает работать по-старому. {what}, когда вы закроете игру"
    )


__all__ = [
    "filter_refused",
    "is_filter_refusal",
    "keeps_running_text",
    "refusing_protection",
    "running_game_protection",
    "suspected_protection",
]
