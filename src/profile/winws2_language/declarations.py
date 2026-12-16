"""Объявления в пресете winws2: имена, на которые ссылаются другие строки.

Некоторые опции ничего не делают сами, а объявляют имя, которым потом пользуются профили:

- ``--blob=имя:@файл`` — фейк; на него ссылается ``--lua-desync=fake:blob=имя``;
- ``--applist=имя:программа.exe`` — список программ; на него ссылается ``--filter-applist=имя``.

Здесь одно место, которое знает, какие опции объявляют имена и как имя достаётся из значения.
Проверки редактора, подсказки, наведение и добавление профиля из шаблона спрашивают объявленные
имена только отсюда. Новая опция-объявление в движке — одна запись в ``DECLARATIONS``.

В режиме одного профиля (редактор профиля) объявления стоят в начале пресета, а не в тексте
профиля: поэтому имена собираются и из текста, и из полного текста пресета (``context_analysis``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from . import values as V
from .analysis import PresetAnalysis


@dataclass(frozen=True, slots=True)
class DeclarationKind:
    # Опция, которая объявляет имя (без «--»).
    option: str
    # Опция, которая ссылается на имя (без «--»); пусто — ссылки внутри других значений (как blob= в lua-desync).
    reference_option: str
    # Имя из значения объявления; пусто — значение не объявляет имени.
    name_of: Callable[[str], str]
    # Как движок сравнивает имена: winws2 ищет и фейки, и списки программ через strcmp — с учётом регистра.
    case_sensitive: bool = True
    # Слово для человека в сообщениях.
    label: str = ""


DECLARATIONS: dict[str, DeclarationKind] = {
    "blob": DeclarationKind(
        option="blob",
        reference_option="",
        name_of=lambda value: V.parse_blob_value(value).name,
        label="фейк",
    ),
    "applist": DeclarationKind(
        option="applist",
        reference_option="filter-applist",
        name_of=lambda value: V.parse_applist_value(value)[0],
        label="список программ",
    ),
}


def normalize_name(kind: str, name: str) -> str:
    spec = DECLARATIONS[kind]
    clean = str(name or "").strip()
    return clean if spec.case_sensitive else clean.lower()


def declared_in_lines(kind: str, lines: Iterable[str]) -> dict[str, list[str]]:
    """Объявления из строк текста пресета (без разбора всего пресета): имя → значения после «имя:».

    Нужна там, где есть только строки преамбулы (``profile.program_lists``)."""
    spec = DECLARATIONS[kind]
    prefix = f"--{spec.option}="
    found: dict[str, list[str]] = {}
    for raw in lines or ():
        line = str(raw or "").strip()
        if not line.lower().startswith(prefix):
            continue
        value = line[len(prefix):]
        name = spec.name_of(value)
        if name:
            found.setdefault(normalize_name(kind, name), []).append(value.partition(":")[2].strip())
    return found


def declared_names(kind: str, *analyses: PresetAnalysis | None) -> set[str]:
    """Имена, объявленные опцией ``kind`` в любом из разобранных текстов (профиль и его пресет)."""
    spec = DECLARATIONS[kind]
    names: set[str] = set()
    for analysis in analyses:
        if analysis is None:
            continue
        for option in analysis.options_named(spec.option):
            name = spec.name_of(option.value or "")
            if name:
                names.add(normalize_name(kind, name))
    return names


def reference_check_names(kind: str, analysis: PresetAnalysis, context_analysis: PresetAnalysis | None) -> set[str] | None:
    """Имена, с которыми сверять ссылки. Целый пресет — пустое множество: имена копятся по ходу текста,
    потому что движок читает опции по порядку и объявление должно стоять выше ссылки. Один профиль —
    объявления из пресета; текста пресета нет — None: сверять не с чем, и это не ошибка."""
    if not analysis.fragment:
        return set()
    if context_analysis is None:
        return None
    return declared_names(kind, context_analysis)


__all__ = [
    "DECLARATIONS",
    "DeclarationKind",
    "declared_in_lines",
    "declared_names",
    "normalize_name",
    "reference_check_names",
]
