"""The engines start with no console at all, so Windows runs no «Console Window Host» next to them.

Owner 2026-12-18: «что за console host и нужен ли он? … уберем conhost, сделаем правильнее архитектурно».
CREATE_NO_WINDOW gave winws2.exe a hidden console and a conhost.exe (5.7 MB); DETACHED_PROCESS gives none.
"""

from __future__ import annotations

from pathlib import Path

from winws_runtime.runners.constants import CREATE_NO_WINDOW, DETACHED_PROCESS, ENGINE_CREATION_FLAGS

ROOT = Path(__file__).resolve().parents[1] / "src"
# every place that starts winws2.exe / winws.exe, with how many launches it has
ENGINE_LAUNCHES = {
    "winws_runtime/runners/zapret2_runner.py": 2,   # the preset check and the start
    "winws_runtime/runners/zapret1_runner.py": 2,
    "orchestra/orchestra_runner.py": 1,
    "blockcheck/strategy_search/winws_session.py": 1,
}


def test_engines_start_without_a_console():
    assert ENGINE_CREATION_FLAGS == DETACHED_PROCESS
    assert not ENGINE_CREATION_FLAGS & CREATE_NO_WINDOW  # a hidden console still means a conhost


def test_every_engine_launch_uses_the_one_flag():
    for name, launches in ENGINE_LAUNCHES.items():
        text = (ROOT / name).read_text(encoding="utf-8")
        assert text.count("creationflags=ENGINE_CREATION_FLAGS") == launches, name
        assert "CREATE_NO_WINDOW" not in text, name
