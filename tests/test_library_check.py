"""Библиотеки новой версии открываются заранее, один раз на версию (platforms.windows.library_check)."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from platforms.windows import library_check  # noqa: E402


def test_libraries_needed_soon_go_first(tmp_path):
    for name in ("a.pyd", "Qt6/Qt6Quick.dll", "psutil/_psutil_windows.pyd", "readme.txt", "cryptography/_rust.pyd"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"")
    names = [Path(path).name for path in library_check.libraries_of(tmp_path)]
    assert set(names[:2]) == {"_psutil_windows.pyd", "_rust.pyd"}
    assert sorted(names[2:]) == ["Qt6Quick.dll", "a.pyd"]


def test_every_library_is_opened_once_and_the_slow_one_is_named(monkeypatch):
    monkeypatch.setattr(library_check, "SLOW_S", 0.05)
    opened, lock = [], threading.Lock()

    def touch(path):
        with lock:
            opened.append(path)
        if path == "slow.pyd":
            time.sleep(0.08)
        return path != "gone.pyd"

    check = library_check.LibraryCheck(touch)
    text = check.report(check.run([f"{n}.pyd" for n in range(20)] + ["slow.pyd", "gone.pyd"]))
    assert sorted(opened) == sorted([f"{n}.pyd" for n in range(20)] + ["slow.pyd", "gone.pyd"])
    assert "21 шт." in text and "не открылось 1" in text and "slow.pyd 0.1 с" in text


def test_only_the_first_start_of_a_version(tmp_path):
    stamp = tmp_path / "tmp" / library_check.STAMP_NAME
    assert library_check.is_first_start(stamp, "22.0.1.108")
    assert not library_check.is_first_start(stamp, "22.0.1.108")
    assert library_check.is_first_start(stamp, "22.0.1.109")


def test_without_a_place_for_the_stamp_nothing_is_done(tmp_path):
    (tmp_path / "tmp").write_text("файл вместо папки", encoding="utf-8")
    assert not library_check.is_first_start(tmp_path / "tmp" / library_check.STAMP_NAME, "22.0.1.108")
