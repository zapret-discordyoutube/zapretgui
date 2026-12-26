"""Сетевая карта и её драйвер одной строкой журнала: на быстром канале ядро процессора занимает именно он (владелец 2026-12-26:
«какой драйвер, что держит процессор»). Читается только реестр, один раз за запуск программы, в фоне."""

from __future__ import annotations

_LIMIT = 4


def describe(cards: list[dict]) -> str:
    parts = []
    for card in cards[:_LIMIT]:
        rss = {"0": "выключена", "1": "включена"}.get(str(card.get("rss")), "")
        queues = str(card.get("queues") or "")
        spread = f", раздача по ядрам {rss}" + (f" (очередей {queues})" if queues and rss == "включена" else "") if rss else ""
        parts.append(f"{card.get('name') or '?'}: драйвер {card.get('version') or '?'} от {card.get('date') or '?'}{spread}")
    return "🖧 СЕТЕВАЯ КАРТА: " + "; ".join(parts) if parts else ""


_line: str | None = None


def card_line() -> str:
    global _line
    if _line is None:
        from platforms.windows.network_cards import read_cards

        _line = describe(read_cards())
    return _line
