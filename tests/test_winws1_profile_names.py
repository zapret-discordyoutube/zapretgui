"""Имя профиля в пресетах winws (Zapret 1) — только --comment: с --name= движок не запускается (14 человек, 2026-12-21…23)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from core.paths import AppPaths
from presets.preset_contract import normalize_preset_source_for_save, winws1_profile_names_to_comments
from profile.parser import parse_preset_text
from profile.serializer import append_profile_from_template, serialize_preset
from profile.template_catalog import load_profile_templates

CATALOGS = Path(__file__).resolve().parents[1] / "src" / "system" / "strategy_catalogs" / "winws1"
TEMPLATES = """# Profile templates: all profiles

--name=YouTube · превью роликов
--filter-tcp=443
--hostlist=lists/i-ytimg.txt

--new

--name=Tanki X
--filter-tcp=443
--filter-applist=tankix
"""


@pytest.fixture
def paths(tmp_path):
    folder = tmp_path / "system" / "templates"
    folder.mkdir(parents=True)
    (folder / "all_profiles.txt").write_text(TEMPLATES, encoding="utf-8")
    return AppPaths(user_root=tmp_path, local_root=tmp_path)


def test_a_profile_added_from_a_template_speaks_the_language_of_the_engine(paths):
    base = "--wf-tcp=443\n\n--comment=Первый\n--filter-tcp=80\n--dpi-desync=fake\n"
    for engine, wanted in (("winws1", "--comment="), ("winws2", "--name=")):
        template = next(iter(load_profile_templates(paths, engine).values()))
        assert template.name == "YouTube · превью роликов"
        text = serialize_preset(append_profile_from_template(parse_preset_text(base, engine=engine), template))
        assert f"{wanted}YouTube · превью роликов" in text
        assert ("--name=" in text) == (engine == "winws2")


def test_program_filter_templates_are_offered_only_to_winws2(paths):
    assert [p.name for p in load_profile_templates(paths, "winws1").values()] == ["YouTube · превью роликов"]
    assert len(load_profile_templates(paths, "winws2")) == 2


def test_saving_repairs_a_winws1_preset_and_leaves_winws2_alone():
    text = "# --name=в комментарии\n--wf-tcp=443\n--name=Discord · картинки\n--filter-tcp=443 --name=Второй\n"
    saved = normalize_preset_source_for_save(text, "winws1")
    assert saved == "# --name=в комментарии\n--wf-tcp=443\n--comment=Discord · картинки\n--filter-tcp=443 --comment=Второй\n"
    assert winws1_profile_names_to_comments(saved) == saved
    assert "--name=Discord · картинки" in normalize_preset_source_for_save(text, "winws2")


def test_every_catalog_strategy_can_be_written_into_a_profile():
    """Стратегия с --ipcache-hostname в первой строке не записывалась, а «---dpi-desync» winws не понимает."""
    checked = 0
    for catalog in sorted(CATALOGS.glob("*.txt")):
        for block in re.split(r"^\[", catalog.read_text(encoding="utf-8"), flags=re.M)[1:]:
            lines = [line.strip() for line in block.split("\n")[1:] if line.strip().startswith("-")]
            assert all(re.match(r"--[a-z]", line) for line in lines), (catalog.name, lines)
            head = "--comment=x\n--filter-tcp=443\n--hostlist=lists/a.txt\n"
            profile = parse_preset_text(head + "\n".join(lines) + "\n", engine="winws1").profiles[0]
            assert [s.text for s in profile.segments if s.kind == "strategy"] == lines, catalog.name
            checked += bool(lines)
    assert checked > 100


def test_the_cache_option_in_the_header_does_not_start_a_profile():
    text = "--ipcache-hostname=1\n--wf-tcp-out=443\n\n--name=Первый\n--filter-tcp=443\n--lua-desync=pass\n"
    for engine in ("winws1", "winws2"):
        preset = parse_preset_text(text, engine=engine)
        assert len(preset.profiles) == 1
        assert preset.preamble_lines == ["--ipcache-hostname=1", "--wf-tcp-out=443", ""]
