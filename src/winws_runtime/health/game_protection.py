"""Работающая защита игр от читов — по службам и драйверам, которые она ставит в Windows.

Отказ «на объект ссылаются другие объекты» (0x8032000A) в отчётах 2026-12-22 встречается в основном у людей, которые
играют в игры с защитой в ядре: 6 из 11 против 55 из 410 остальных; о том же пишут другие программы на WinDivert (Riot
Vanguard, Easy Anti-Cheat). Причиной это не доказано, поэтому здесь только факт «защита сейчас работает»: он идёт в журнал
и в подсказку. Игру и её защиту программа не трогает.
"""

from __future__ import annotations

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
            continue
        if info is not None and info.state == winapi.SERVICE_RUNNING:
            found.append(title)
    return found


__all__ = ["running_game_protection"]
