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
