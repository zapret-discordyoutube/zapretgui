from __future__ import annotations

import re
from pathlib import Path

from settings.mode import (
    DEFAULT_LAUNCH_METHOD,
    ENGINE_WINWS1,
    ENGINE_WINWS2,
    engine_for_launch_method,
    is_preset_launch_method,
    normalize_launch_method,
)

from .models import ProfileSegment
from .parser import parse_preset_text
from .serializer import serialize_preset
from utils.hidden_errors import hidden_error


# Малое окно приёма: окно 1 с множителем 2¹ — сервер видит «принимаю 2 байта». С октября 2026 ТСПУ режет TLS
# с части адресов по ответу сервера, читая его в пределах окна клиента; окно больше 2 байт (прежнее scale=6 —
# 64 байта) он читает и режет. Множитель задаётся при открытии соединения: скорость падает до его конца.
WINWS2_WSSIZE_LINE = "--lua-desync=wssize:wsize=1:scale=1"
_WINWS2_WSSIZE_LINE = WINWS2_WSSIZE_LINE
# Любая прежняя строка малого окна (scale=6 из старых версий): переключатель её узнаёт и убирает.
_ANY_WINWS2_WSSIZE_LINE = re.compile(r"^--lua-desync=wssize:wsize=\d+:scale=\d+$")
# Профили малого окна, которые пишет «Подбор стратегии» («wssize: <сайт>»): ими управляет он, не переключатель.
SEARCH_WINDOW_PROFILE_PREFIX = "wssize: "
_WINWS1_WSSIZE_LINES = ("--wssize", "1:6", "--wssize-forced-cutoff=0")


def get_additional_settings_state(profile_services, launch_method: str = DEFAULT_LAUNCH_METHOD) -> dict[str, bool]:
    discord_restart = True
    try:
        from discord.discord_restart import get_discord_restart_setting

        discord_restart = bool(get_discord_restart_setting(default=True))
    except Exception:
        hidden_error()

    return {
        "discord_restart": discord_restart,
        "wssize_enabled": get_wssize_enabled(profile_services, launch_method=launch_method),
        "debug_log_enabled": get_debug_log_enabled(profile_services, launch_method=launch_method),
    }


def get_wssize_enabled(profile_services, *, launch_method: str = DEFAULT_LAUNCH_METHOD) -> bool:
    preset, _manifest = _load_selected_profile_preset(profile_services, launch_method)
    return any(_profile_has_wssize(profile) for profile in _wssize_target_profiles(preset))


class WssizeNoAddressProfiles(ValueError):
    """В пресете нет профиля по адресам, куда малое окно можно поставить."""


def set_wssize_enabled(profile_services, enabled: bool, *, launch_method: str = DEFAULT_LAUNCH_METHOD) -> bool:
    """Включает/выключает wssize во включённых TCP/443 profile-ах.

    Меняется только строка wssize: остальные строки стратегии, их порядок и
    ветки profile остаются как в файле. Выключенные (`--skip`) profile-ы не
    трогаются — пользователь управляет работающим трафиком.

    winws2: wssize ставится перед первой строкой стратегии profile. Это его
    место по семантике zapret2: техника нулевой фазы меняет окно уже в SYN,
    а у SYN пейлоад `empty`, поэтому инстанс после ограничивающего
    `--payload=tls_client_hello` его бы не увидел. Диапазон по умолчанию
    (`--out-range=a`) ему не вреден — wssize сам отключается (cutoff) на
    первом пакете с данными.

    winws2: малое окно ставится только в profile-ы по адресам (ipset) без
    списка доменов. В SYN имени сайта ещё нет, и profile по доменам его не
    видит: там строка ничего не делала (руководство zapret2, wssize). Прежние
    строки малого окна (scale=6) убираются из всех TCP/443 profile-ов.
    Profile-ы «wssize: <сайт>» от подбора стратегии не трогаются.
    """
    preset, _manifest = _load_selected_profile_preset(profile_services, launch_method)
    targets = _wssize_target_profiles(preset)
    winws2 = str(preset.engine or "").strip().lower() != ENGINE_WINWS1
    if enabled and not targets:
        if winws2:
            raise WssizeNoAddressProfiles(
                "в выбранном пресете нет профиля по адресам (ipset) для порта 443. В профиле по списку доменов "
                "малое окно не работает: имя сайта в первом пакете соединения ещё не известно. Адреса, где оно "
                "нужно, найдёт «Подбор стратегии» в BlockCheck"
            )
        return False
    cleaned = _wssize_cleanup_profiles(preset) if winws2 else targets

    changed = False
    target_ids = {id(profile) for profile in targets}
    for profile in cleaned:
        segments = _segments_without_wssize(preset.engine, profile.segments)
        if enabled and id(profile) in target_ids:
            segments = _segments_with_wssize(preset.engine, segments)
        if [segment.text for segment in segments] == [segment.text for segment in profile.segments]:
            continue
        profile.segments = segments
        changed = True

    if changed:
        _save_selected_profile_preset(profile_services, preset, launch_method)
    return True


def _wssize_target_profiles(preset) -> list:
    """Куда ставится малое окно: включённые TCP/443 profile-ы; у winws2 — только по адресам."""
    winws2 = str(getattr(preset, "engine", "") or "").strip().lower() != ENGINE_WINWS1
    return [
        profile
        for profile in preset.profiles
        if bool(getattr(profile, "enabled", False))
        and _profile_tcp_includes_443(profile)
        and (not winws2 or (_profile_matches_by_address(profile) and not _is_search_window_profile(profile)))
    ]


def _wssize_cleanup_profiles(preset) -> list:
    """Откуда убирается прежнее малое окно: все TCP/443 profile-ы, кроме тех, что ведёт подбор стратегии."""
    return [
        profile
        for profile in preset.profiles
        if _profile_tcp_includes_443(profile) and not _is_search_window_profile(profile)
    ]


def _profile_matches_by_address(profile) -> bool:
    """Profile выбирается по адресу уже на первом пакете: есть ipset и нет списка доменов."""
    match = profile.match
    by_address = bool(getattr(match, "ipset_lines", None) or getattr(match, "inline_ipset_lines", None))
    by_names = bool(getattr(match, "hostlist_lines", None) or getattr(match, "hostlist_domains_lines", None))
    return by_address and not by_names


def _is_search_window_profile(profile) -> bool:
    return str(getattr(profile, "name", "") or "").startswith(SEARCH_WINDOW_PROFILE_PREFIX)


def _segments_with_wssize(engine: str, segments: list) -> list:
    insert_at = next(
        (index for index, segment in enumerate(segments) if segment.kind in {"strategy", "strategy_filter"}),
        None,
    )
    if insert_at is None:
        insert_at = len(segments)
        while insert_at > 0 and segments[insert_at - 1].kind == "blank":
            insert_at -= 1
    wssize_segments = [
        ProfileSegment(kind="strategy", text=line, name=name, value=value)
        for line in _wssize_lines_for_engine(engine)
        for name, _separator, value in (line.partition("="),)
    ]
    return [*segments[:insert_at], *wssize_segments, *segments[insert_at:]]


def _segments_without_wssize(engine: str, segments: list) -> list:
    strategy_positions = [index for index, segment in enumerate(segments) if segment.kind == "strategy"]
    strategy_texts = [str(segments[index].text or "").strip() for index in strategy_positions]
    kept_texts = _remove_wssize_lines(engine, strategy_texts)
    if len(kept_texts) == len(strategy_texts):
        return list(segments)
    dropped: set[int] = set()
    kept_iter = iter(kept_texts)
    next_kept = next(kept_iter, None)
    for index, text in zip(strategy_positions, strategy_texts):
        if next_kept is not None and text == next_kept:
            next_kept = next(kept_iter, None)
            continue
        dropped.add(index)
    return [segment for index, segment in enumerate(segments) if index not in dropped]


def get_debug_log_enabled(profile_services, *, launch_method: str = DEFAULT_LAUNCH_METHOD) -> bool:
    return bool(get_debug_log_file(profile_services, launch_method=launch_method))


def get_debug_log_file(profile_services, *, launch_method: str = DEFAULT_LAUNCH_METHOD) -> str:
    text, _manifest = _load_selected_source_text(profile_services, launch_method)
    return _extract_debug_log_file(text)


def set_debug_log_enabled(profile_services, enabled: bool, *, launch_method: str = DEFAULT_LAUNCH_METHOD) -> bool:
    text, manifest = _load_selected_source_text(profile_services, launch_method)
    display_name = str(getattr(manifest, "name", "") or "").strip() or Path(str(getattr(manifest, "file_name", "") or "")).stem
    rewritten = _rewrite_debug_log_setting(text, display_name, bool(enabled))
    if rewritten != text:
        _save_selected_source_text(profile_services, rewritten, launch_method)
    return True


def _load_selected_profile_preset(profile_services, launch_method: str):
    text, manifest = _load_selected_source_text(profile_services, launch_method)
    engine = _engine_for_method(launch_method)
    return parse_preset_text(text, engine=engine, source_name=getattr(manifest, "file_name", "")), manifest


def _save_selected_profile_preset(profile_services, preset, launch_method: str) -> None:
    _save_selected_source_text(profile_services, serialize_preset(preset), launch_method)


def _load_selected_source_text(profile_services, launch_method: str) -> tuple[str, object]:
    method = normalize_launch_method(launch_method, default="")
    if not is_preset_launch_method(method):
        raise ValueError(f"Unsupported profile settings launch method: {launch_method}")
    return profile_services._presets_feature.read_selected_preset_source(method)


def _save_selected_source_text(profile_services, source_text: str, launch_method: str) -> None:
    method = normalize_launch_method(launch_method, default="")
    if not is_preset_launch_method(method):
        raise ValueError(f"Unsupported profile settings launch method: {launch_method}")
    profile_services._presets_feature.save_selected_preset_source(method, source_text)


def _engine_for_method(launch_method: str) -> str:
    return engine_for_launch_method(launch_method)


def _wssize_lines_for_engine(engine: str) -> tuple[str, ...]:
    return _WINWS1_WSSIZE_LINES if str(engine or "").strip().lower() == ENGINE_WINWS1 else (_WINWS2_WSSIZE_LINE,)


def _profile_has_wssize(profile) -> bool:
    engine = str(getattr(profile, "engine", "") or "").strip().lower()
    lines = [str(line or "").strip().lower() for line in getattr(profile.strategy, "strategy_lines", ()) or () if str(line or "").strip()]
    if engine == ENGINE_WINWS1:
        return any(line.startswith("--wssize") for line in lines)
    return _WINWS2_WSSIZE_LINE in lines


def _remove_wssize_lines(engine: str, lines: list[str]) -> list[str]:
    if str(engine or "").strip().lower() != ENGINE_WINWS1:
        return [line for line in lines if not _ANY_WINWS2_WSSIZE_LINE.match(line.strip().lower())]

    cleaned: list[str] = []
    skip_next_value = False
    for line in lines:
        lowered = line.lower()
        if skip_next_value and re.fullmatch(r"\d+\s*:\s*\d+", lowered):
            skip_next_value = False
            continue
        skip_next_value = False
        if lowered.startswith("--wssize"):
            if lowered == "--wssize":
                skip_next_value = True
            continue
        cleaned.append(line)
    return cleaned


def _profile_tcp_includes_443(profile) -> bool:
    for line in profile.match.filter_lines:
        stripped = str(line or "").strip()
        if not stripped.lower().startswith("--filter-tcp="):
            continue
        value = stripped.split("=", 1)[1].strip() if "=" in stripped else ""
        if _ports_include_443(value):
            return True
    return False


def _ports_include_443(value: str) -> bool:
    for raw_part in str(value or "").split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "-" in part:
            try:
                start_s, end_s = part.split("-", 1)
                start = int(start_s.strip())
                end = int(end_s.strip())
            except Exception:
                hidden_error()
                continue
            if start <= 443 <= end:
                return True
            continue
        try:
            if int(part) == 443:
                return True
        except Exception:
            hidden_error()
            continue
    return False


def _extract_debug_log_file(source_text: str) -> str:
    text = (source_text or "").replace("\r\n", "\n").replace("\r", "\n")
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped.lower().startswith("--debug="):
            continue
        value = stripped.split("=", 1)[1].strip() if "=" in stripped else ""
        return value.lstrip("@").replace("\\", "/").lstrip("/")
    return ""


def _build_stable_debug_log_file(preset_name: str) -> str:
    safe_name = re.sub(r"[^\w.-]+", "_", str(preset_name or "").strip(), flags=re.UNICODE).strip("._")
    if not safe_name:
        safe_name = "preset"
    from presets.preset_text_ops import DEBUG_LOG_DIR

    return f"{DEBUG_LOG_DIR}/{safe_name}_debug.log"


def _default_debug_insert_index(lines: list[str]) -> int:
    insert_at = 0
    for idx, raw in enumerate(lines):
        stripped = raw.strip()
        if stripped.startswith("--lua-init="):
            insert_at = idx + 1
    if insert_at:
        return insert_at

    header_end = 0
    for idx, raw in enumerate(lines):
        stripped = raw.strip()
        if stripped.startswith("#") or not stripped:
            header_end = idx + 1
            continue
        break
    return header_end


def _rewrite_debug_log_setting(source_text: str, preset_name: str, enabled: bool) -> str:
    text = (source_text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.splitlines()

    existing_value = ""
    existing_insert_at: int | None = None
    cleaned: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if stripped.lower().startswith("--debug="):
            if not existing_value:
                existing_value = stripped.split("=", 1)[1].strip() if "=" in stripped else ""
                existing_value = existing_value.lstrip("@").replace("\\", "/").lstrip("/")
                existing_insert_at = len(cleaned)
            continue
        cleaned.append(raw)

    if enabled:
        debug_file = existing_value or _build_stable_debug_log_file(preset_name)
        debug_line = f"--debug=@{debug_file}"
        insert_at = existing_insert_at if existing_insert_at is not None else _default_debug_insert_index(cleaned)
        if insert_at < 0:
            insert_at = 0
        if insert_at > len(cleaned):
            insert_at = len(cleaned)
        cleaned.insert(insert_at, debug_line)

    return "\n".join(cleaned).rstrip("\n") + "\n"
