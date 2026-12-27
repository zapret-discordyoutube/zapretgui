import unittest
from unittest.mock import patch

from winws_runtime.runtime import process_probe


class ProcessProbePathTests(unittest.TestCase):
    def test_normalize_path_strips_extended_windows_prefix(self) -> None:
        with (
            patch.object(process_probe.os.path, "abspath", side_effect=lambda value: value),
            patch.object(process_probe.os.path, "normcase", side_effect=lambda value: value.lower()),
        ):
            normalized = process_probe._normalize_path(r"\\?\C:\Zapret\Dev\exe\winws2.exe")

        self.assertEqual(normalized, r"c:\zapret\dev\exe\winws2.exe")

    def test_normalize_path_strips_extended_unc_prefix(self) -> None:
        with (
            patch.object(process_probe.os.path, "abspath", side_effect=lambda value: value),
            patch.object(process_probe.os.path, "normcase", side_effect=lambda value: value.lower()),
        ):
            normalized = process_probe._normalize_path(r"\\?\UNC\server\share\winws.exe")

        self.assertEqual(normalized, r"\\server\share\winws.exe")


if __name__ == "__main__":
    unittest.main()


def test_engine_moved_aside_by_a_file_update_is_still_ours(monkeypatch):
    """Owner 2026-12-18: the update switched the bypass off for ~25 s and tabs opened then hung. The file update
    now moves the running engine into <root>/.update and the new version hands over to its own engine."""
    from winws_runtime.runtime import process_probe

    monkeypatch.setattr(process_probe, "_moved_engine_dir", lambda: "c:\\zapret\\dev\\.update\\")
    assert process_probe.is_moved_own_engine("C:\\Zapret\\Dev\\.update\\22.0.1.0\\swap\\old\\exe\\winws2.exe")
    assert not process_probe.is_moved_own_engine("C:\\Zapret\\Dev\\exe\\winws2.exe")
    assert not process_probe.is_moved_own_engine("C:\\Other\\.update\\winws2.exe")


def _scan(monkeypatch, own, running):
    from types import SimpleNamespace

    from winws_runtime.runtime import process_probe

    monkeypatch.setattr(process_probe, "current_platform", lambda: SimpleNamespace(has=lambda _cap: True))
    monkeypatch.setattr(process_probe, "exe_path_for_launch_method", lambda _mode: str(own))
    monkeypatch.setattr(process_probe, "_iter_winws_process_entries", lambda *_names: [(5, "winws2.exe")])
    monkeypatch.setattr(process_probe, "_query_process_image_path", lambda _pid: str(running))
    return process_probe.scan_winws_processes()


def test_engine_renamed_by_the_installer_is_not_another_bypass(tmp_path, monkeypatch):
    # report of 22.0.1.130: exe\is-l555vqc81r.tmp, our own running engine, was closed as another bypass
    own = tmp_path / "exe" / "winws2.exe"
    own.parent.mkdir()
    own.write_bytes(b"new")
    found = _scan(monkeypatch, own, own.with_name("is-l555vqc81r.tmp"))
    assert found.foreign_paths == {} and found.canonical_pids == {"winws2.exe": [5]}


def test_own_engine_under_another_spelling_of_its_folder_is_not_another_bypass(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    (real / "winws2.exe").write_bytes(b"engine")
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    found = _scan(monkeypatch, tmp_path / "link" / "winws2.exe", real / "winws2.exe")
    assert found.foreign_paths == {} and found.canonical_pids == {"winws2.exe": [5]}
    other = tmp_path / "other" / "winws2.exe"
    other.parent.mkdir()
    other.write_bytes(b"engine")
    assert _scan(monkeypatch, tmp_path / "link" / "winws2.exe", other).foreign_paths == {5: str(other)}
