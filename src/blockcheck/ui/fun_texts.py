"""Весёлые фразы для экранов проверок: пока ждём — не скучно.

Правило: шутка сопровождает работу, но не заменяет смысл. Вердикты и советы
пишутся в других местах точно и серьёзно; здесь — только «что сейчас
происходит», рассказанное с улыбкой.

Сами фразы лежат рядом: ``fun_texts_ru.py`` и ``fun_texts_en.py``. Наборы
нарочно большие (не меньше 50 в каждом блоке) и у каждого блока свои: фразы
идут в случайном порядке без повторов (см. ``ui.widgets.fun.ticker``), и от
проверки к проверке текст разный. Каждая фраза — одна короткая строка.
"""

from __future__ import annotations

import random

from blockcheck.ui.fun_state_lines_en import EN as _STATE_LINES_EN
from blockcheck.ui.fun_state_lines_ru import RU as _STATE_LINES_RU
from blockcheck.ui.fun_texts_en import EN as _EN
from blockcheck.ui.fun_texts_ru import RU as _RU
from utils.hidden_errors import hidden_error

# Функции обхода → набор фраз. Первое совпадение по порядку выигрывает.
_TECHNIQUE_KEYS: tuple[tuple[str, str], ...] = (
    ("hostfake", "hostfake"),
    ("syndata", "syndata"),
    ("oob", "oob"),
    ("seqovl", "seqovl"),
    ("disorder", "disorder"),
    ("split", "split"),
    ("fake", "fake"),
    ("udplen", "udp"),
    ("quic", "udp"),
)


def phrases(kind: str, language: str | None = None) -> tuple[str, ...]:
    table = _EN if str(language or "").lower().startswith("en") else _RU
    return table.get(kind) or _RU.get(kind) or _RU["scan_generic"]


def technique_kind(strategy_args: str) -> str:
    """Какой набор фраз подходит стратегии (по её функциям ``--lua-desync``)."""
    text = str(strategy_args or "").lower()
    for needle, kind in _TECHNIQUE_KEYS:
        if needle in text:
            return kind
    return "scan_generic"


def strategy_phrases(strategy_args: str, language: str | None = None) -> tuple[str, ...]:
    return phrases(technique_kind(strategy_args), language)


_rng = random.Random()


def _interface_language() -> str:
    """Язык интерфейса для панелей, которым его не передали."""
    try:
        from settings.appearance import peek_warmed_ui_language

        return str(peek_warmed_ui_language() or "")
    except Exception:
        hidden_error()
        return ""


def state_lines(kind: str, language: str | None = None) -> tuple[str, ...]:
    """Набор шуток под заголовком итога на языке интерфейса."""
    if language is None:
        language = _interface_language()
    table = _STATE_LINES_EN if str(language or "").lower().startswith("en") else _STATE_LINES_RU
    return table.get(kind) or _STATE_LINES_RU.get(kind, ())


def state_line(kind: str, language: str | None = None) -> str:
    """Одна шутка под заголовок итога, каждый раз новая; пусто — показывать нечего."""
    pool = state_lines(kind, language)
    return _rng.choice(pool) if pool else ""


def show_state_line(ticker, kind: str, language: str | None = None) -> None:
    """Ставит в остановленную бегущую строку одну шутку состояния (или прячет строку)."""
    text = state_line(kind, language) if kind else ""
    ticker.stop(text)
    ticker.setVisible(bool(text))


__all__ = ["phrases", "show_state_line", "state_line", "state_lines", "strategy_phrases", "technique_kind"]
