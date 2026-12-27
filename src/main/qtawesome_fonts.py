"""Шрифты значков qtawesome: файлы читает фоновый поток, поток окна получает готовое.

Сама библиотека делает всё при первом значке и в потоке окна: читает каждый шрифт дважды (сверка MD5 и загрузка), разбирает
списки значков, а на Windows ещё копирует шрифты в личную папку шрифтов пользователя и записывает их в реестр. Скопированный
файл проверяет антивирус, и окно стоит: отчёты 22.0.1.105–136, «iconic_font:_install_fonts» и «iconic_font:load_font», до 12 с.
Для показа значков копия не нужна: Qt берёт шрифт из памяти. Прежний путь библиотеки остаётся запасным — для Windows, где
загрузка шрифтов из памяти запрещена правилом безопасности.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from types import ModuleType

# Дольше окно готовых файлов не ждёт: библиотека прочитает их сама.
WAIT_LIMIT_S = 5.0
# Такое ожидание окна уже заметно глазу, о нём остаётся строка в журнале.
NOTED_WAIT_S = 0.2


def read_font(folder: str, bundle) -> tuple[str, bytes, dict[str, str]]:
    """(префикс, файл шрифта, имя значка → символ)."""
    prefix, font_file, names_file = bundle[:3]
    with open(os.path.join(folder, font_file), "rb") as stream:
        data = stream.read()
    with open(os.path.join(folder, names_file), encoding="utf-8") as stream:
        names = json.load(stream)
    return prefix, data, {name: chr(int(code, 16)) for name, code in names.items()}


class IconFonts:
    """Подменяет ``qtawesome._instance``: первый значок берёт шрифты, уже прочитанные фоновым потоком."""

    def __init__(self, module: ModuleType, log: Callable[[str], None]) -> None:
        self._module, self._log = module, log
        self._library_way = module._instance
        self._ready = threading.Event()
        self._fonts: tuple = ()
        module._instance = self.instance

    def read(self) -> None:
        """Фоновый поток."""
        try:
            folder = os.path.join(os.path.dirname(os.path.realpath(self._module.__file__)), "fonts")
            self._fonts = tuple(read_font(folder, bundle) for bundle in self._module._BUNDLED_FONTS)
        except Exception as exc:
            self._log(f"Шрифты значков заранее не прочитаны ({exc}): их прочитает поток окна")
        finally:
            self._ready.set()

    def instance(self):
        """Поток окна, при каждом новом значке."""
        ready = self._module._resource["iconic"]
        if ready is not None and self._module.has_valid_font_ids(ready):
            return ready
        self._module._resource["iconic"] = self._from_memory()
        return self._library_way()

    def _from_memory(self):
        """Набор значков из прочитанных файлов; None — пусть грузит сама библиотека."""
        from PyQt6.QtGui import QFontDatabase

        started = time.perf_counter()
        in_time = self._ready.wait(WAIT_LIMIT_S)
        waited = time.perf_counter() - started
        if waited >= NOTED_WAIT_S:
            self._log(f"Шрифты значков: окно ждало их чтения {waited:.1f} с" + ("" if in_time else ", не дождалось и читает само"))
        if not in_time or not self._fonts:
            return None
        iconic = self._module.IconicFont()
        for prefix, data, names in self._fonts:
            number = QFontDatabase.addApplicationFontFromData(data)
            families = QFontDatabase.applicationFontFamilies(number) if number != -1 else []
            if not families:
                self._log(f"Windows не приняла шрифт значков {prefix} из памяти: он будет установлен файлом")
                return None
            iconic.fontids[prefix], iconic.fontname[prefix] = number, families[0]
            iconic.fontdata[prefix], iconic.charmap[prefix] = data, names
        return iconic


__all__ = ["IconFonts", "NOTED_WAIT_S", "WAIT_LIMIT_S", "read_font"]
