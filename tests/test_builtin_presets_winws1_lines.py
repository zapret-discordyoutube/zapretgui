"""Строки встроенных пресетов Zapret 1, которые winws.exe не примет.

Автоотчёты 2026-12-21: у людей не запускались пресеты, а на win10 движок отверг 5 встроенных: в четырёх
«--hostlist=» получил файл и имена сайтов через запятую («cannot access hostlist file 'lists/discord-updates.txt,
stable.dl2…'»), в одном — «-dpi-desync-fake-tls=» с одним дефисом и без папки bin («could not read
tls_clienthello_18.bin»).
"""

from __future__ import annotations

import re
from pathlib import Path

BUILTIN = Path(__file__).resolve().parents[1] / "src" / "presets" / "builtin" / "winws1"
_FILE_OPTION = re.compile(r"^--(hostlist|hostlist-exclude|ipset|ipset-exclude)=(.+)$")
_FAKE_FILE = re.compile(r"^--dpi-desync-(fake-[a-z0-9-]+|split-seqovl-pattern)=(?!0x)([^,]+\.bin)$")


def _lines():
    for path in sorted(BUILTIN.glob("*.txt")):
        for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            yield path.name, number, raw.strip()


def test_list_options_name_one_file():
    bad = [f"{name}:{n}: {line}" for name, n, line in _lines()
           if (m := _FILE_OPTION.match(line)) and "," in m.group(2)]
    assert not bad, "файлы списков — по одному на строку, имена сайтов — в --hostlist-domains=:\n" + "\n".join(bad)


def test_options_have_two_dashes():
    bad = [f"{name}:{n}: {line}" for name, n, line in _lines() if re.match(r"^-[a-z]{2,}", line)]
    assert not bad, "\n".join(bad)


def test_fake_files_live_in_bin():
    bad = [f"{name}:{n}: {line}" for name, n, line in _lines()
           if (m := _FAKE_FILE.match(line)) and "/" not in m.group(2) and not m.group(2).startswith("@")]
    assert not bad, "\n".join(bad)
