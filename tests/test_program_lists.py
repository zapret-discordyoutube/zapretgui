"""Списки программ (--applist, zapret2 v1.0.9): объявление в пресете при добавлении профиля и текст условий."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

PROJECT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(PROJECT_SRC) not in sys.path:
    sys.path.insert(0, str(PROJECT_SRC))

from profile.conditions_text import conditions_summary  # noqa: E402
from profile.parser import parse_preset_text  # noqa: E402
from profile.program_lists import (  # noqa: E402
    declared_program_lists,
    profile_program_lists,
    with_declared_program_lists,
)
from profile.serializer import serialize_preset  # noqa: E402

PRESET = """# Preset: probe
# BuiltinVersion: 1.0

--lua-init=@lua/zapret-lib.lua

--ctrack-disable=0
--ipcache-hostname=1

--blob=zero256:@bin/zero_256.bin

--wf-tcp-out=80,443

--name=Сайт
--filter-tcp=443
--hostlist=lists/probe.txt
--lua-desync=pass
"""

TEMPLATE = """--name=Tanki X UDP
--filter-udp=443-65535
--filter-applist=tankix
"""


class ProgramListTests(unittest.TestCase):
    def test_template_profile_brings_its_list_declaration_above_the_profiles(self) -> None:
        preset = parse_preset_text(PRESET, engine="winws2", source_name="probe.txt")
        template = parse_preset_text(TEMPLATE, engine="winws2").profiles[0]
        self.assertEqual(profile_program_lists(template), ("tankix",))

        updated, added = with_declared_program_lists(preset, template)

        self.assertEqual(added, ("--applist=tankix:tankix.exe",))
        lines = updated.preamble_lines
        # Перед фейками: объявление стоит в преамбуле, выше любого профиля, как требует движок.
        self.assertLess(lines.index("--applist=tankix:tankix.exe"), lines.index("--blob=zero256:@bin/zero_256.bin"))
        self.assertIn("--applist=tankix:tankix.exe", serialize_preset(updated))

    def test_declared_list_is_not_added_twice_and_unknown_list_is_not_invented(self) -> None:
        preset = parse_preset_text(PRESET.replace("--ipcache-hostname=1", "--ipcache-hostname=1\n--applist=tankix:other.exe"),
                                   engine="winws2", source_name="probe.txt")
        template = parse_preset_text(TEMPLATE, engine="winws2").profiles[0]
        self.assertEqual(with_declared_program_lists(preset, template)[1], ())
        self.assertEqual(declared_program_lists(preset.preamble_lines), {"tankix": ("other.exe",)})

        # winws2 сравнивает имена списков с учётом регистра (strcmp): «TankiX» — другой список, «tankix» нужен свой.
        other_case = parse_preset_text(PRESET.replace("--ipcache-hostname=1", "--ipcache-hostname=1\n--applist=TankiX:other.exe"),
                                       engine="winws2", source_name="probe.txt")
        self.assertEqual(with_declared_program_lists(other_case, template)[1], ("--applist=tankix:tankix.exe",))

        unknown = parse_preset_text(TEMPLATE.replace("tankix", "mygame"), engine="winws2").profiles[0]
        self.assertEqual(with_declared_program_lists(preset, unknown)[1], ())

    def test_file_list_is_kept_as_file(self) -> None:
        self.assertEqual(declared_program_lists(["--applist=games:@lists/games.txt"]), {"games": ("@lists/games.txt",)})

    def test_conditions_name_the_programs(self) -> None:
        text = conditions_summary(match_lines=("--filter-udp=443-65535", "--filter-applist=tankix"), match_summary="",
                                  filter_value="", in_range="", out_range="")
        self.assertIn("только программы: tankix", text)
        negated = conditions_summary(match_lines=("--filter-tcp=443", "--filter-applist=games", "--filter-applist-neg"),
                                     match_summary="", filter_value="", in_range="", out_range="")
        self.assertIn("кроме программ: games", negated)


RULE_PRESET = """# Preset: probe
# BuiltinVersion: 1.0

--lua-init=@lua/zapret-lib.lua
--ctrack-disable=0
--applist=tankix:tankix.exe

--wf-tcp-out=80,443

--name=zapret.moe
--filter-tcp=443
--hostlist=lists/zapret-moe.txt
--lua-desync=pass

--new

--name=Tanki X
--filter-tcp=80,443-65535
--filter-applist=tankix
--lua-desync=pass

--new

--name=Tanki X UDP
--filter-udp=443-65535
--filter-applist=tankix
--lua-desync=pass

--new

--name=Все сайты
--filter-tcp=443
--lua-desync=pass
"""


class ProfileProgramsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.preset = parse_preset_text(RULE_PRESET, engine="winws2", source_name="probe.txt")

    def index(self, preset, name: str) -> int:
        return next(i for i, profile in enumerate(preset.profiles) if profile.name == name)

    def test_new_profile_goes_before_all_sites_not_before_the_game_profile(self) -> None:
        from profile.editable_settings import new_profile_insert_index

        self.assertEqual(new_profile_insert_index(self.preset), self.index(self.preset, "Все сайты"))

    def test_shared_game_list_is_read_and_edited_in_one_place(self) -> None:
        from profile.program_lists import read_profile_programs, with_profile_programs

        tank = self.index(self.preset, "Tanki X")
        current = read_profile_programs(self.preset, self.preset.profiles[tank])
        self.assertEqual((current.list_name, current.programs, current.shared_with), ("tankix", ("tankix.exe",), ("Tanki X UDP",)))
        updated = with_profile_programs(self.preset, tank, "tankix.exe, C:\\Games\\TXLauncher.exe")
        self.assertEqual([line for line in updated.preamble_lines if line.startswith("--applist=")],
                         ["--applist=tankix:tankix.exe,TXLauncher.exe"])
        udp = updated.profiles[self.index(updated, "Tanki X UDP")]
        self.assertEqual(read_profile_programs(updated, udp).programs, ("tankix.exe", "TXLauncher.exe"))

    def test_own_list_is_created_and_removed_with_the_last_reference(self) -> None:
        from profile.program_lists import read_profile_programs, with_profile_programs

        site = self.index(self.preset, "zapret.moe")
        updated = with_profile_programs(self.preset, site, "firefox.exe", negated=True)
        profile = updated.profiles[site]
        self.assertIn("--filter-applist=prog_zapret_moe", profile.match.all_lines())
        self.assertIn("--filter-applist-neg", profile.match.all_lines())
        self.assertIn("--applist=prog_zapret_moe:firefox.exe", updated.preamble_lines)
        self.assertTrue(read_profile_programs(updated, profile).negated)
        cleared = with_profile_programs(updated, site, "")
        self.assertEqual(serialize_preset(cleared), serialize_preset(self.preset))

    def test_file_list_is_not_rewritten(self) -> None:
        from profile.program_lists import with_profile_programs

        preset = parse_preset_text(RULE_PRESET.replace("--applist=tankix:tankix.exe", "--applist=tankix:@lists/tankix-apps.txt"),
                                   engine="winws2", source_name="probe.txt")
        with self.assertRaises(ValueError):
            with_profile_programs(preset, self.index(preset, "Tanki X"), "a.exe")

    def test_preset_rule_profiles_come_first_and_leave_no_trace(self) -> None:
        from profile.program_lists import read_preset_program_rule, with_preset_program_rule

        only = with_preset_program_rule(self.preset, "only", "steam.exe chrome.exe")
        self.assertEqual([p.name for p in only.profiles[:3]], ["Программы без обхода", "Неузнанные программы", "zapret.moe"])
        self.assertEqual(only.profiles[0].match.all_lines(), ["--filter-applist=zg_only", "--filter-applist-neg"])
        self.assertEqual(only.profiles[1].match.all_lines(), ["--filter-app-status=unknown"])
        self.assertEqual(read_preset_program_rule(only).programs, ("steam.exe", "chrome.exe"))
        skip = with_preset_program_rule(only, "skip", "game.exe")
        self.assertEqual([p.name for p in skip.profiles[:2]], ["Программы без обхода", "zapret.moe"])
        self.assertNotIn("--applist=zg_only:steam.exe,chrome.exe", skip.preamble_lines)
        self.assertEqual(serialize_preset(with_preset_program_rule(skip, "off", ())), serialize_preset(self.preset))


class ServiceProgramsTests(unittest.TestCase):
    """Поле «Программы» страницы профиля через настоящий сервис: в файл пресета ложатся нужные строки."""

    def test_saving_conditions_with_programs_writes_the_preset(self) -> None:
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch

        from core.paths import AppPaths
        from profile.service import ProfilePresetService

        class _Store:
            text = RULE_PRESET

            def read_selected_preset_source(self, _launch_method):
                return self.text, SimpleNamespace(file_name="test.txt", name="test")

            def save_selected_preset_source(self, _launch_method, text):
                self.text = text

        store = _Store()
        settings_dir = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("settings.store.MAIN_DIRECTORY", settings_dir))
        base = PROJECT_SRC.resolve()
        feature = SimpleNamespace(_presets_feature=store, _app_paths=AppPaths(user_root=base, local_root=base))
        service = ProfilePresetService(feature, "zapret2_mode")

        payload = service.get_profile_setup("profile:1")
        self.assertEqual((payload.programs, payload.programs_list_name, payload.programs_shared_with),
                         (("tankix.exe",), "tankix", ("Tanki X UDP",)))
        common = dict(filter_kind="hostlist", filter_value="", in_range="x", out_range="a")
        # Без поля (None) программы не трогаются.
        service.update_winws2_editable_settings("profile:1", **common)
        self.assertIn("--applist=tankix:tankix.exe", store.text)
        service.update_winws2_editable_settings("profile:1", programs="tankix.exe, TXLauncher.exe", **common)
        self.assertIn("--applist=tankix:tankix.exe,TXLauncher.exe", store.text)
        service.update_winws2_editable_settings("profile:0", programs="firefox.exe", programs_negated=True,
                                                filter_kind="hostlist", filter_value="lists/zapret-moe.txt",
                                                in_range="x", out_range="a")
        self.assertIn("--applist=prog_zapret_moe:firefox.exe", store.text)
        self.assertEqual(service.get_profile_setup("profile:0").programs_negated, True)


if __name__ == "__main__":
    unittest.main()
