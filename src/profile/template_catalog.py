from __future__ import annotations

from pathlib import Path

from core.paths import AppPaths
from log.log import log

from settings.mode import ENGINE_WINWS1

from .models import EngineName, Profile
from .parser import parse_preset_text


# Чего winws (Zapret 1) не знает: профиль с фильтром по программе ему не добавить.
_WINWS2_ONLY_PREFIXES = ("--filter-applist", "--filter-app-status")


def profile_template_root(paths: AppPaths) -> Path:
    """Каталог UI-шаблонов profile рядом с программой, подготовленный установщиком."""
    return paths.local_root / "system" / "templates"  # папка программы, не данных человека (см. strategy_catalog_root)


def load_profile_templates(paths: AppPaths, engine: EngineName) -> dict[str, Profile]:
    """Читает UI-шаблоны profile.

    Это не runtime storage: шаблоны нужны только для создания нового profile
    внутри выбранного preset. После добавления в preset живёт обычный profile.
    """
    normalized_engine = str(engine or "").strip().lower()
    path = profile_template_root(paths) / "all_profiles.txt"
    templates: dict[str, Profile] = {}
    if not path.exists():
        return templates

    seen_signatures: set[str] = set()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        if normalized_engine == ENGINE_WINWS1:
            # Файл шаблонов написан для winws2. Имя профиля у winws — --comment: с --name= он не запускается
            # («unknown option -- name=…», 14 человек в отчётах 2026-12-21…23 после добавления профиля).
            from presets.preset_contract import winws1_profile_names_to_comments

            text = winws1_profile_names_to_comments(text)
        preset = parse_preset_text(
            text,
            engine=normalized_engine,
            source_name=path.name,
        )
    except Exception as exc:
        log(f"ProfileTemplateCatalog: не удалось прочитать {path.name}: {exc}", "DEBUG")
        return templates

    for profile in preset.profiles:
        signature = profile.match_signature
        if not signature or signature in seen_signatures:
            continue
        if normalized_engine == ENGINE_WINWS1 and any(
            segment.text.strip().lower().startswith(_WINWS2_ONLY_PREFIXES) for segment in profile.segments
        ):
            continue
        if getattr(profile.strategy, "strategy_lines", ()):
            log(f"ProfileTemplateCatalog: {path.name} содержит strategy, шаблон пропущен", "DEBUG")
            continue
        template_id = f"all_profiles:{profile.index}"
        templates[template_id] = profile
        seen_signatures.add(signature)

    return templates
