"""Снимок падения от Windows: какой модуль упал и кто был в стеке (автоотчёты 2026-12-25)."""

from __future__ import annotations

import struct

from reports import previous_crash
from reports.minidump import read


def _dump(path, *, address, stack, code=0xC0000005):
    """Маленький файл того же вида, что пишет Windows: два модуля, два потока, исключение во втором."""
    names = [r"C:\Zapret\Dev\_internal\Qt6Core.dll", r"C:\Windows\System32\ntdll.dll"]
    bases = [(0x7FF000000000, 0x600000), (0x7FFE00000000, 0x200000)]
    body = bytearray(32 + 3 * 12)
    def put(blob):
        at = len(body)
        body.extend(blob)
        return at
    name_at = [put(struct.pack("<I", len(n.encode("utf-16-le"))) + n.encode("utf-16-le") + b"\0\0") for n in names]
    modules = struct.pack("<I", 2) + b"".join(struct.pack("<QIIII", base, size, 0, 0, at) + bytes(84) for (base, size), at in zip(bases, name_at))
    stack_at = put(b"".join(struct.pack("<Q", value) for value in stack))
    threads = struct.pack("<I", 2)
    for tid, size, at in ((11, 0, 0), (22, len(stack) * 8, stack_at)):
        threads += struct.pack("<IIIIQ", tid, 0, 0, 0, 0) + struct.pack("<QII", 0x1000, size, at) + struct.pack("<II", 0, 0)
    rows = [(4, modules), (3, threads), (6, struct.pack("<IIIIQQ", 22, 0, code, 0, 0, address) + bytes(120))]
    table = b"".join(struct.pack("<III", kind, len(blob), put(blob)) for kind, blob in rows)
    body[0:16] = struct.pack("<4sIII", b"MDMP", 0xA793, 3, 32)
    body[32:32 + len(table)] = table
    path.write_bytes(bytes(body))
    return path


def test_the_guilty_module_and_the_callers_are_read(tmp_path):
    got = read(_dump(tmp_path / "a.dmp", address=0x7FF000076B29, stack=[5, 0x7FF000001000, 0x7FF000001000, 0x123456789, 0x7FFE00016A00]))
    assert (got["code"], got["module"], got["offset"], got["threads"]) == ("c0000005", "Qt6Core.dll", "76b29", 2)
    assert got["stack"] == ["Qt6Core.dll+1000", "ntdll.dll+16a00"]


def test_code_outside_of_every_module_still_has_callers(tmp_path):
    got = read(_dump(tmp_path / "a.dmp", address=0x1FF9A3537FF, stack=[0x7FFE00016A00]))
    assert got["module"] == "unknown" and got["offset"] == "1ff9a3537ff" and got["stack"] == ["ntdll.dll+16a00"]


def test_a_broken_file_is_no_answer(tmp_path):
    (tmp_path / "b.dmp").write_bytes(b"MDMP" + bytes(40))
    (tmp_path / "c.dmp").write_bytes(b"hello")
    assert read(tmp_path / "b.dmp") == {} and read(tmp_path / "c.dmp") == {} and read(tmp_path / "none.dmp") == {}


def test_the_report_about_the_last_run_names_the_module(tmp_path, monkeypatch):
    from datetime import datetime

    said = []
    monkeypatch.setattr("log.log.log", lambda text, level="INFO": said.append((level, text)))
    log_file = tmp_path / "faulthandler.log"
    log_file.write_text(f"Session started: {datetime.now()} (PID 77)\nWindows fatal exception: access violation\n\n"
                        'Thread 0x1 (most recent call first):\n  File "a.py", line 1 in f\n', encoding="utf-8")
    dump = {"code": "c0000005", "module": "Qt6Core.dll", "offset": "76b29", "stack": ["Qt6Core.dll+1000", "ntdll.dll+16a00"]}
    summary = previous_crash.find(log_file, alive=lambda _s: False, fault=lambda _pid: {"missing": "нет записи"}, dumped=lambda pid: dump if pid == 77 else {})
    assert summary["module"] == "Qt6Core.dll" and summary["dump"] is True and summary["event"] == ""
    assert "упал: код c0000005 в Qt6Core.dll+76b29" in said[-1][1] and "Qt6Core.dll+1000 < ntdll.dll+16a00" in said[-1][1]
    assert previous_crash.frames(summary)[0] == "Qt6Core.dll+76b29"


def _registry(monkeypatch):
    """Маленький реестр в памяти: на Linux настоящего нет."""
    import sys
    import types
    from contextlib import nullcontext

    keys: dict[str, dict] = {}
    reg = types.ModuleType("winreg")
    for name in ("HKEY_LOCAL_MACHINE", "KEY_READ", "KEY_WRITE", "KEY_WOW64_64KEY", "REG_EXPAND_SZ", "REG_DWORD"):
        setattr(reg, name, 0)

    def open_key(_root, path, *_a):
        if path not in keys:
            raise FileNotFoundError(path)
        return nullcontext(keys[path])

    reg.CreateKeyEx = lambda _root, path, *_a: nullcontext(keys.setdefault(path, {}))
    reg.OpenKeyEx = open_key
    reg.SetValueEx = lambda key, name, _zero, _kind, value: key.__setitem__(name, value)
    reg.QueryValueEx = lambda key, name: (key[name], 0)
    reg.DeleteKeyEx = lambda _root, path, *_a: keys.pop(path)
    monkeypatch.setitem(sys.modules, "winreg", reg)
    return keys


def test_only_our_own_request_is_taken_back(tmp_path, monkeypatch):
    from platforms.windows import crash_dumps

    keys = _registry(monkeypatch)
    crash_dumps.enable(("Zapret.exe", "Other.exe"), tmp_path / "dev")
    crash_dumps.enable(("Zapret.exe",), tmp_path / "stable")
    crash_dumps.disable(("Zapret.exe", "Other.exe", "None.exe"), tmp_path / "dev")
    assert [path.rsplit("\\", 1)[1] for path in keys] == ["Zapret.exe"]


def test_a_run_from_sources_asks_for_nothing(monkeypatch):
    """Иначе Windows сохраняла бы снимки всех программ на Python."""
    from platforms.windows import crash_dumps
    from reports import public

    asked = []
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setattr(crash_dumps, "enable", lambda names, *_a: asked.append(names))
    monkeypatch.setattr("config.runtime_layout.is_packaged_runtime", lambda: False)
    public._ask_windows_for_dumps()
    assert asked == []
    monkeypatch.setattr("config.runtime_layout.is_packaged_runtime", lambda: True)
    public._ask_windows_for_dumps()
    assert len(asked) == 1


def test_the_program_asks_under_its_own_name_and_takes_back_the_wrong_one(tmp_path, monkeypatch):
    """Собранная программа на sys.executable отвечает «python.exe»: 22.0.1.103 просила снимки чужих программ на Python."""
    from platforms.windows import crash_dumps
    from reports import public

    keys = _registry(monkeypatch)
    crash_dumps.enable(("python.exe",), tmp_path)
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setattr("sys.executable", r"C:\Zapret\Dev\_internal\python.exe")
    monkeypatch.setattr("config.runtime_layout.is_packaged_runtime", lambda: True)
    monkeypatch.setattr(crash_dumps, "folder", lambda: tmp_path)
    public._ask_windows_for_dumps()
    assert [path.rsplit("\\", 1)[1] for path in keys] == ["Zapret.exe"]
    public._ask_windows_for_dumps(False)
    assert not keys


def test_somebody_elses_request_for_python_stays(tmp_path, monkeypatch):
    from platforms.windows import crash_dumps

    keys = _registry(monkeypatch)
    crash_dumps.enable(("python.exe",), tmp_path / "developer")
    crash_dumps.enable(("Zapret.exe",), tmp_path / "ours")
    assert len(keys) == 2


def test_kaspersky_is_told_the_file_that_exists(monkeypatch):
    from startup import kaspersky

    monkeypatch.setattr("sys.executable", r"C:\Zapret\Dev\_internal\python.exe")
    monkeypatch.setattr(kaspersky, "_check_kaspersky_warning_disabled", lambda: False)
    notice = str(kaspersky.build_kaspersky_notification())
    assert "Zapret.exe" in notice and "python.exe" not in notice
