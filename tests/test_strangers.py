"""Кто чужой сидит внутри программы, когда она или движок падает (автоотчёты 2026-12-25, ZAP-DF1A)."""

from __future__ import annotations

from platforms.windows import strangers

MAKERS = {"aswhook.dll": "Avast Software", "ntdll.dll": "Microsoft Corporation", "hook64.dll": "Some Overlay", "icu.dll": "The ICU Project"}


def _company(path):
    return MAKERS.get(path.rsplit("\\", 1)[-1].lower(), "")


def test_only_strangers_are_named_and_no_folder_is_told():
    paths = [r"C:\Zapret\Dev\_internal\Zapret.exe", r"C:\ZAPRET\DEV\_internal\Qt6Core.dll", r"C:\Windows\System32\ntdll.dll",
             r"C:\Windows\System32\nomaker.dll", r"C:\Windows\System32\icu.dll", r"C:\Windows\System32\hook64.dll", r"C:\Program Files\Avast\aswhook.dll",
             r"C:\Users\Ivan\AppData\x.dll", r"C:\Program Files\Avast\aswhook.dll"]
    got = strangers.pick(paths, r"C:\Zapret\Dev", r"C:\Windows", _company)
    assert got == ["hook64.dll (Some Overlay)", "aswhook.dll (Avast Software)", "x.dll (издатель не указан)"]


def test_a_neighbour_folder_with_the_same_beginning_is_not_ours():
    assert strangers.pick([r"C:\Zapret\Dev2\a.dll"], r"C:\Zapret\Dev", r"C:\Windows", _company) == ["a.dll (издатель не указан)"]


def test_the_crash_line_of_the_engine_names_them(monkeypatch):
    from winws_runtime.health import engine_crash

    said = []
    monkeypatch.setattr(engine_crash, "crash_record", lambda _name: "")
    monkeypatch.setattr(engine_crash, "log", lambda line, level="INFO": said.append(line))
    monkeypatch.setattr("reports.public.request_log_upload", lambda *_a: None)
    monkeypatch.setattr(strangers, "text", lambda: "чужие библиотеки внутри программы: aswhook.dll (Avast Software)")
    engine_crash.report_engine_crash("winws2.exe", 0xC0000005, {}).join(5)
    assert said[0].endswith("не появилась; чужие библиотеки внутри программы: aswhook.dll (Avast Software)")
