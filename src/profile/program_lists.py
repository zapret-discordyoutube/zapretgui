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

from dataclasses import replace
from typing import Iterable, Mapping

from .models import Preset, Profile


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
    """Списки, объявленные строками ``--applist=имя:программы`` (имя в нижнем регистре → программы).
    Список из файла (``имя:@файл``) даёт кортеж с одной строкой ``@файл``."""
    found: dict[str, list[str]] = {}
    for raw in lines or ():
        line = str(raw or "").strip()
        if not line.lower().startswith(APPLIST_OPTION):
            continue
        name, sep, rest = line[len(APPLIST_OPTION):].partition(":")
        if not sep or not name.strip():
            continue
        bucket = found.setdefault(name.strip().lower(), [])
        bucket.extend([rest.strip()] if rest.strip().startswith("@") else _names(rest))
    return {name: tuple(items) for name, items in found.items()}


def profile_program_lists(profile: Profile) -> tuple[str, ...]:
    """Имена списков, на которые ссылается профиль (``--filter-applist=``), по порядку, без повторов."""
    seen: list[str] = []
    for raw in profile.match.all_lines():
        line = str(raw or "").strip()
        if line.lower().startswith(FILTER_APPLIST_OPTION):
            for name in _names(line[len(FILTER_APPLIST_OPTION):]):
                if name.lower() not in seen:
                    seen.append(name.lower())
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


__all__ = [
    "APPLIST_OPTION",
    "FILTER_APPLIST_OPTION",
    "KNOWN_PROGRAM_LISTS",
    "declared_program_lists",
    "profile_program_lists",
    "with_declared_program_lists",
]
