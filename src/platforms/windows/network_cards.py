"""Настоящие сетевые карты компьютера: имя, версия и дата драйвера, раздача пакетов по ядрам. Только чтение реестра."""

from __future__ import annotations

_NET_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}"
_PHYSICAL = 0x4  # NCF_PHYSICAL: настоящее устройство, не туннель и не виртуальный коммутатор


def read_cards() -> list[dict]:
    try:
        import winreg
    except ImportError:
        return []
    cards: list[dict] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _NET_CLASS)
    except OSError:
        return []
    with root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                    def value(name: str, key=key):
                        try:
                            return winreg.QueryValueEx(key, name)[0]
                        except OSError:
                            return None

                    if not int(value("Characteristics") or 0) & _PHYSICAL:
                        continue
                    cards.append({"name": value("DriverDesc"), "version": value("DriverVersion"), "date": value("DriverDate"),
                                  "rss": value("*RSS"), "queues": value("*NumRssQueues")})
            except OSError:
                continue  # раздел Properties открыт только системе
    return cards
