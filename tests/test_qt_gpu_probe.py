"""Qt не спрашивает видеокарту при создании окна (platforms.windows.qt_gpu_probe): из-за этого вопроса окно стояло секунды."""

from __future__ import annotations

import ctypes
import inspect
import struct

import pytest

from platforms.windows import qt_gpu_probe


def _library(*imports: tuple[str, list[str | int]], magic: int = 0x20B) -> ctypes.Array:
    """Загруженная 64-битная библиотека в памяти: заголовки и таблица импорта, больше ничего."""
    image = bytearray(0x3000)
    struct.pack_into("<I", image, 0x3C, 0x80)
    header = 0x80 + 24
    struct.pack_into("<H", image, header, magic)
    struct.pack_into("<I", image, header + 120, 0x400)
    free, slots = 0x800, 0x2000
    for number, (dll, functions) in enumerate(imports):
        names = free
        free += 8 * (len(functions) + 1)
        for index, function in enumerate(functions):
            if isinstance(function, int):
                value = function | 1 << 63
            else:
                value = free
                image[free + 2:free + 2 + len(function)] = function.encode()
                free += len(function) + 4
            struct.pack_into("<Q", image, names + 8 * index, value)
        image[free:free + len(dll)] = dll.encode()
        struct.pack_into("<5I", image, 0x400 + 20 * number, names, 0, 0, free, slots + 0x100 * number)
        free += len(dll) + 2
    return ctypes.create_string_buffer(bytes(image), len(image))


def _slot(library, dll: str, function: str) -> int:
    base = ctypes.addressof(library)
    found = qt_gpu_probe.import_slot(base, dll, function)
    return found - base if found else 0


def test_the_cell_of_the_right_function_of_the_right_library_is_found():
    library = _library(("USER32.dll", ["GetDC", "Direct3DCreate9"]), ("d3d9.dll", [7, "Direct3DCreate9Ex", "Direct3DCreate9"]))
    assert _slot(library, "D3D9.dll", "Direct3DCreate9") == 0x2100 + 16
    assert _slot(library, "user32.dll", "GetDC") == 0x2000


@pytest.mark.parametrize("library", [
    _library(("USER32.dll", ["GetDC"])),
    _library(("d3d9.dll", ["Direct3DCreate9Ex"])),
    _library(),
    _library(("d3d9.dll", ["Direct3DCreate9"]), magic=0x10B),
])
def test_a_library_of_another_make_is_left_alone(library):
    assert _slot(library, "d3d9.dll", "Direct3DCreate9") == 0


def test_the_question_is_taken_away_before_the_first_window():
    """После QApplication (она загружает qwindows.dll) и до всего, что может создать окно."""
    from main import qt_runtime

    source = inspect.getsource(qt_runtime.ensure_qt_runtime)
    assert source.index("QApplication(sys.argv)") < source.index("prepare_first_window()") < source.index("install_fluent_translator")


def test_a_failure_does_not_stop_the_program(monkeypatch):
    from platforms.windows.desktop import WindowsDesktop

    lines = []
    monkeypatch.setattr("log.log.log", lambda text, level="INFO": lines.append((level, text)))
    monkeypatch.setattr(qt_gpu_probe, "skip_qt_gpu_probe", lambda: 1 / 0)
    WindowsDesktop().prepare_first_window()
    assert lines == [("INFO", "Qt спросит видеокарту при создании окна: ZeroDivisionError: division by zero")]
