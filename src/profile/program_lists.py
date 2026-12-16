"""Списки программ (``--applist``) и их объявление в пресете.

Начиная с zapret2 v1.0.9 профиль winws2 можно ограничить программами: в преамбуле пресета
объявляется именованный список ``--applist=tankix:tankix.exe``, а профиль выбирает его строкой
``--filter-applist=tankix``. Движок узнаёт программу по первому пакету соединения (таблица
соединений Windows) и выбирает профиль, только если программа в списке; неузнанная программа
профиль не выбирает никогда. ``--filter-applist-neg`` обращает условие: «все программы, кроме».

Правила движка (nfq2/nfqws.c, applist.c), которые здесь учтены:

- имя списка — часть значения ``--applist=`` до первого ``:``; повтор с тем же именем дописывает
  программы в тот же список, поэтому лишняя строка не ломает запуск, но и не нужна;
- ``--filter-applist`` ищет список в момент разбора, значит объявление должно стоять ВЫШЕ профиля —
  в преамбуле, до первого профиля;
- программы — имена exe без папки, регистр не важен.

Пресет — источник истины: при запуске ничего не подставляется. Объявление дописывается только
по явному действию пользователя (добавить профиль из шаблона, который ссылается на список), так же
как ``--blob=`` для фейков стратегии (``profile.preset_blob_declarations``).
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import re
from typing import Iterable, Mapping

from .models import Preset, Profile
from .winws2_language.declarations import declared_in_lines, normalize_name


# Известные списки программ: имя списка → программы. Профиль-шаблон из all_profiles.txt ссылается на
# имя (``--filter-applist=tankix``), а объявление при добавлении профиля берётся отсюда.
KNOWN_PROGRAM_LISTS: Mapping[str, tuple[str, ...]] = {
    "tankix": ("tankix.exe",),
}

APPLIST_OPTION = "--applist="
FILTER_APPLIST_OPTION = "--filter-applist="


def _names(value: str) -> list[str]:
    return [item.strip() for item in str(value or "").split(",") if item.strip()]


def declared_program_lists(lines: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """Списки, объявленные строками ``--applist=имя:программы`` (имя → программы; регистр имени важен, как в
    движке). Список из файла (``имя:@файл``) даёт кортеж с одной строкой ``@файл``. Разбор — общий модуль
    объявлений ``winws2_language.declarations``."""
    found: dict[str, list[str]] = {}
    for name, values in declared_in_lines("applist", lines).items():
        bucket = found.setdefault(name, [])
        for rest in values:
            bucket.extend([rest] if rest.startswith("@") else _names(rest))
    return {name: tuple(items) for name, items in found.items()}


def profile_program_lists(profile: Profile) -> tuple[str, ...]:
    """Имена списков, на которые ссылается профиль (``--filter-applist=``), по порядку, без повторов."""
    seen: list[str] = []
    for raw in profile.match.all_lines():
        line = str(raw or "").strip()
        if line.lower().startswith(FILTER_APPLIST_OPTION):
            for name in _names(line[len(FILTER_APPLIST_OPTION):]):
                if normalize_name("applist", name) not in seen:
                    seen.append(normalize_name("applist", name))
    return tuple(seen)


def _insert_index(preamble: list[str]) -> int:
    """Куда вставить объявление: после последнего ``--applist=``; иначе перед первым ``--blob=``/``--wf-``;
    иначе в конец преамбулы перед пустыми строками."""
    last = [index for index, line in enumerate(preamble) if line.strip().lower().startswith(APPLIST_OPTION)]
    if last:
        return last[-1] + 1
    for index, line in enumerate(preamble):
        if line.strip().startswith(("--blob=", "--wf-")):
            return index
    end = len(preamble)
    while end > 0 and not preamble[end - 1].strip():
        end -= 1
    return end


def with_declared_program_lists(
    preset: Preset,
    profile: Profile,
    known: Mapping[str, tuple[str, ...]] = KNOWN_PROGRAM_LISTS,
) -> tuple[Preset, tuple[str, ...]]:
    """Дописать в преамбулу объявления списков программ профиля, которых в пресете ещё нет.

    Возвращает (пресет, добавленные строки). Список, которого нет ни в пресете, ни в ``known``,
    не выдумывается: профиль останется с ссылкой, а редактор покажет «список не объявлен выше».
    """
    declared = declared_program_lists(preset.preamble_lines)
    added: list[str] = []
    for name in profile_program_lists(profile):
        if name in declared or name not in known or not known[name]:
            continue
        added.append(f"{APPLIST_OPTION}{name}:{','.join(known[name])}")
    if not added:
        return preset, ()
    preamble = list(preset.preamble_lines)
    at = _insert_index(preamble)
    preamble[at:at] = added
    return replace(preset, preamble_lines=preamble), tuple(added)


def is_program_scoped(match_lines: Iterable[str]) -> bool:
    """Профиль ограничен своими программами: ``--filter-applist`` без ``-neg`` или ``--filter-app-status=unknown``.

    Такой профиль ловит программу (игру), а не сайты: он не «на всё», не «на все сайты», и проверки Zapret
    (BlockCheck, отчёт о покрытии) через него не идут. Одно место для этого правила: ``editable_settings``
    (куда ставить новый профиль), ``blockcheck.preset_match`` и тесты пресетов спрашивают только его."""
    lines = [str(line or "").strip().lower() for line in match_lines or ()]
    if any(line == "--filter-app-status=unknown" for line in lines):
        return True
    has_list = any(line.startswith(FILTER_APPLIST_OPTION) for line in lines)
    negated = any(line in ("--filter-applist-neg", "--filter-applist-neg=1") for line in lines)
    return has_list and not negated


# --- программы одного профиля ---------------------------------------------------------------------

_FILTER_PREFIXES = (FILTER_APPLIST_OPTION, "--filter-applist-neg")


@dataclass(frozen=True)
class ProfilePrograms:
    list_name: str = ""
    programs: tuple[str, ...] = ()
    negated: bool = False
    # Список читается из файла (``имя:@файл``): поле его не правит.
    from_file: str = ""
    # Другие профили пресета с тем же списком: правка списка меняет и их.
    shared_with: tuple[str, ...] = ()


def normalize_programs(text: str | Iterable[str]) -> tuple[str, ...]:
    """Имена программ из поля: через запятую, пробел или с новой строки; папка отбрасывается, без повторов."""
    raw = text if not isinstance(text, str) else re.split(r"[,;\s]+", text)
    seen: list[str] = []
    for item in raw:
        name = str(item or "").strip().strip('"').strip("'")
        name = re.split(r"[\\/]", name)[-1].strip()
        if name and name.lower() not in [known.lower() for known in seen]:
            seen.append(name)
    return tuple(seen)


def read_profile_programs(preset: Preset, profile: Profile) -> ProfilePrograms:
    names = profile_program_lists(profile)
    if not names:
        return ProfilePrograms()
    lines = [str(line or "").strip().lower() for line in profile.match.all_lines()]
    negated = any(line in ("--filter-applist-neg", "--filter-applist-neg=1") for line in lines)
    declared = declared_program_lists(preset.preamble_lines)
    name = names[0]
    items = declared.get(name, ())
    from_file = items[0][1:] if len(items) == 1 and items[0].startswith("@") else ""
    shared = tuple(
        str(other.display_name or other.name or "").strip()
        for other in preset.profiles
        if other is not profile and name in profile_program_lists(other)
    )
    return ProfilePrograms(name, () if from_file else tuple(items), negated, from_file, shared)


def _slug(text: str) -> str:
    translit = str.maketrans("абвгдеёжзийклмнопрстуфхцчшщъыьэюя", "abvgdeejziiklmnoprstufhccss_y_eua")
    slug = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower().translate(translit)).strip("_")
    return slug[:24] or "profile"


def _free_list_name(preset: Preset, base: str) -> str:
    taken = set(declared_program_lists(preset.preamble_lines))
    for profile in preset.profiles:
        taken.update(profile_program_lists(profile))
    name, number = base, 2
    while name in taken:
        name, number = f"{base}_{number}", number + 1
    return name


def _set_declaration(preamble: list[str], name: str, programs: tuple[str, ...]) -> list[str]:
    """Одна строка объявления списка на месте прежней (первой); прочие строки этого имени убираются."""
    line = f"{APPLIST_OPTION}{name}:{','.join(programs)}"
    result: list[str] = []
    placed = False
    for raw in preamble:
        if name in declared_in_lines("applist", [raw]):
            if not placed:
                result.append(line)
                placed = True
            continue
        result.append(raw)
    if not placed:
        at = _insert_index(result)
        result[at:at] = [line]
    return result


def _drop_unused_declarations(preset: Preset, names: Iterable[str]) -> Preset:
    used: set[str] = set()
    for profile in preset.profiles:
        used.update(profile_program_lists(profile))
    drop = {name for name in names if name not in used}
    if not drop:
        return preset
    preamble = [raw for raw in preset.preamble_lines if not (set(declared_in_lines("applist", [raw])) & drop)]
    return replace(preset, preamble_lines=preamble)


def _profile_text_with_filter(profile: Profile, filter_lines: list[str]) -> str:
    from .derived_cache import profile_raw_text

    lines = [line for line in profile_raw_text(profile).split("\n")
             if not line.strip().lower().startswith(_FILTER_PREFIXES)]
    if not filter_lines:
        return "\n".join(lines)
    # После последней строки условий (--filter-*, списки), иначе после --name, иначе в начало.
    match_prefixes = ("--filter-", "--hostlist", "--ipset")
    at = max((i + 1 for i, line in enumerate(lines) if line.strip().lower().startswith(match_prefixes)), default=0)
    if not at:
        at = next((i + 1 for i, line in enumerate(lines) if line.strip().lower().startswith("--name=")), 0)
    return "\n".join(lines[:at] + filter_lines + lines[at:])


def with_profile_programs(preset: Preset, profile_index: int, programs, *, negated: bool = False) -> Preset:
    """Ограничить профиль программами (или снять ограничение, если список пуст).

    Профиль ссылается на список ``--filter-applist=имя``; список объявлен в начале пресета. Если профиль уже
    ссылается на список (например, общий «tankix» у Tanki X и Tanki X UDP), правится его объявление — и для
    всех профилей с этим списком. Список из файла не переписывается: ``ValueError``.
    """
    from .serializer import with_profile_raw_text

    index = int(profile_index)
    profile = preset.profiles[index]
    wanted = normalize_programs(programs)
    current = read_profile_programs(preset, profile)
    if not wanted:
        updated = with_profile_raw_text(preset, index, _profile_text_with_filter(profile, []))
        return _drop_unused_declarations(updated, profile_program_lists(profile))
    if current.from_file:
        raise ValueError(f"список программ «{current.list_name}» читается из файла {current.from_file}: правьте файл")
    name = current.list_name or _free_list_name(preset, f"prog_{_slug(profile.display_name or profile.name)}")
    filter_lines = [f"{FILTER_APPLIST_OPTION}{name}"] + (["--filter-applist-neg"] if negated else [])
    updated = replace(preset, preamble_lines=_set_declaration(list(preset.preamble_lines), name, wanted))
    return with_profile_raw_text(updated, index, _profile_text_with_filter(updated.profiles[index], filter_lines))


# --- общее правило пресета: «только эти программы» / «никогда не трогать эти программы» ------------

PRESET_RULE_OFF = "off"
PRESET_RULE_ONLY = "only"
PRESET_RULE_SKIP = "skip"
RULE_LIST_ONLY = "zg_only"
RULE_LIST_SKIP = "zg_skip"
RULE_PROFILE_PROGRAMS = "Программы без обхода"
RULE_PROFILE_UNKNOWN = "Неузнанные программы"


@dataclass(frozen=True)
class PresetProgramRule:
    mode: str = PRESET_RULE_OFF
    programs: tuple[str, ...] = ()


def _is_rule_profile(profile: Profile) -> bool:
    names = profile_program_lists(profile)
    if RULE_LIST_ONLY in names or RULE_LIST_SKIP in names:
        return True
    lines = [str(line or "").strip().lower() for line in profile.match.all_lines()]
    return str(profile.name or "").strip() == RULE_PROFILE_UNKNOWN and "--filter-app-status=unknown" in lines


def read_preset_program_rule(preset: Preset) -> PresetProgramRule:
    declared = declared_program_lists(preset.preamble_lines)
    for profile in preset.profiles:
        names = profile_program_lists(profile)
        if RULE_LIST_ONLY in names:
            return PresetProgramRule(PRESET_RULE_ONLY, tuple(declared.get(RULE_LIST_ONLY, ())))
        if RULE_LIST_SKIP in names:
            return PresetProgramRule(PRESET_RULE_SKIP, tuple(declared.get(RULE_LIST_SKIP, ())))
    return PresetProgramRule()


def with_preset_program_rule(preset: Preset, mode: str, programs) -> Preset:
    """Общее правило пресета, как советует автор zapret2: первыми идут профили без действий.

    - ``skip`` — «никогда не трогать эти программы»: профиль ``--filter-applist=zg_skip`` без стратегии
      забирает их соединения раньше всех, и обход их не касается;
    - ``only`` — «только эти программы»: профиль ``--filter-applist=zg_only --filter-applist-neg`` забирает
      все остальные программы, второй — ``--filter-app-status=unknown`` — соединения, чью программу движок
      не узнал; до профилей обхода доходят только выбранные программы;
    - ``off`` или пустой список — правило снимается.
    """
    from .parser import parse_preset_text
    from .serializer import _ensure_profile_boundaries, serialize_preset

    wanted = normalize_programs(programs)
    mode = mode if mode in (PRESET_RULE_ONLY, PRESET_RULE_SKIP) and wanted else PRESET_RULE_OFF
    kept = [profile for profile in preset.profiles if not _is_rule_profile(profile)]
    preamble = [raw for raw in preset.preamble_lines
                if not (set(declared_in_lines("applist", [raw])) & {RULE_LIST_ONLY, RULE_LIST_SKIP})]
    base = deepcopy(replace(preset, preamble_lines=preamble, profiles=kept))
    _ensure_profile_boundaries(base)  # профиль, ставший первым, теряет «--new»
    text = serialize_preset(base)
    if mode == PRESET_RULE_OFF:
        return parse_preset_text(text, engine=preset.engine, source_name=preset.source_name)
    list_name = RULE_LIST_ONLY if mode == PRESET_RULE_ONLY else RULE_LIST_SKIP
    rule_profiles = [f"--name={RULE_PROFILE_PROGRAMS}\n{FILTER_APPLIST_OPTION}{list_name}"
                     + ("\n--filter-applist-neg" if mode == PRESET_RULE_ONLY else "")]
    if mode == PRESET_RULE_ONLY:
        rule_profiles.append(f"--name={RULE_PROFILE_UNKNOWN}\n--filter-app-status=unknown")
    parsed = parse_preset_text(text, engine=preset.engine, source_name=preset.source_name)
    parsed = replace(parsed, preamble_lines=_set_declaration(list(parsed.preamble_lines), list_name, wanted))
    head = parse_preset_text("\n\n--new\n\n".join(rule_profiles), engine=preset.engine).profiles
    combined = deepcopy(replace(parsed, profiles=[*head, *parsed.profiles]))
    # Прежний первый профиль был без «--new»: границы расставляет сериализатор, иначе он слился бы с правилом.
    _ensure_profile_boundaries(combined)
    return parse_preset_text(serialize_preset(combined), engine=preset.engine, source_name=preset.source_name)


__all__ = [
    "PRESET_RULE_OFF",
    "PRESET_RULE_ONLY",
    "PRESET_RULE_SKIP",
    "PresetProgramRule",
    "ProfilePrograms",
    "is_program_scoped",
    "normalize_programs",
    "read_preset_program_rule",
    "read_profile_programs",
    "with_preset_program_rule",
    "with_profile_programs",
    "APPLIST_OPTION",
    "FILTER_APPLIST_OPTION",
    "KNOWN_PROGRAM_LISTS",
    "declared_program_lists",
    "profile_program_lists",
    "with_declared_program_lists",
]
