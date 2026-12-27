"""Шрифты значков: файлы читает фоновый поток, поток окна не трогает ни диск, ни папку шрифтов Windows."""

from __future__ import annotations

import builtins
import threading

import pytest

from main.qtawesome_font_policy import QT_AWESOME_ALLOWED_PREFIXES, configure_qtawesome_module
from main.qtawesome_fonts import IconFonts


@pytest.fixture
def library(monkeypatch):
    import qtawesome
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(qtawesome, "_instance", qtawesome._instance)
    monkeypatch.setattr(qtawesome, "_BUNDLED_FONTS", qtawesome._BUNDLED_FONTS)
    monkeypatch.setitem(qtawesome._resource, "iconic", None)
    configure_qtawesome_module(qtawesome)
    yield qtawesome
    assert app is not None


def _read_in_background(fonts: IconFonts) -> None:
    thread = threading.Thread(target=fonts.read)
    thread.start()
    thread.join()


def test_the_first_icon_reads_nothing_in_the_window_thread(library, monkeypatch):
    said: list[str] = []
    fonts = IconFonts(library, said.append)
    _read_in_background(fonts)
    window, touched, real_open = threading.get_ident(), [], builtins.open

    def spy(path, *args, **kwargs):
        if threading.get_ident() == window:
            touched.append(str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(library.IconicFont, "_install_fonts", lambda *_a, **_k: pytest.fail("шрифт копируется в Windows"))
    icon = library.icon("fa5s.home", color="red")
    assert not icon.isNull() and touched == [] and said == []
    assert library._resource["iconic"] is library._instance()  # второй значок берёт тот же набор


def test_the_prepared_set_is_the_same_as_the_librarys_own(library):
    own = library.IconicFont(*library._BUNDLED_FONTS)
    fonts = IconFonts(library, lambda _text: None)
    _read_in_background(fonts)
    ours = library._instance()
    assert set(ours.charmap) == set(QT_AWESOME_ALLOWED_PREFIXES)
    assert (ours.charmap, ours.fontname, ours.fontdata) == (own.charmap, own.fontname, own.fontdata)
    drawn = [iconic.icon("fa5s.play", color="#112233").pixmap(32, 32).toImage() for iconic in (own, ours)]
    assert drawn[0] == drawn[1]


def test_a_font_refused_from_memory_goes_the_librarys_way(library, monkeypatch):
    said: list[str] = []
    fonts = IconFonts(library, said.append)
    fonts._fonts = (("fa5s", b"no font", {}),)
    fonts._ready.set()
    assert not library.icon("fa5s.home").isNull()
    assert set(library._resource["iconic"].charmap) == set(QT_AWESOME_ALLOWED_PREFIXES)
    assert "не приняла шрифт значков fa5s" in said[0]


def test_files_that_could_not_be_read_are_left_to_the_library(library, monkeypatch):
    said: list[str] = []
    fonts = IconFonts(library, said.append)
    monkeypatch.setattr("main.qtawesome_fonts.read_font", lambda *_a: (_ for _ in ()).throw(OSError("занят")))
    _read_in_background(fonts)
    assert not library.icon("fa5s.home").isNull()
    assert "занят" in said[0]


def test_a_window_that_had_to_wait_says_so(library, monkeypatch):
    monkeypatch.setattr("main.qtawesome_fonts.WAIT_LIMIT_S", 0.3)
    said: list[str] = []
    IconFonts(library, said.append)  # фоновый поток так и не прочитал
    assert not library.icon("fa5s.home").isNull()
    assert "окно ждало их чтения 0.3 с, не дождалось" in said[0]
