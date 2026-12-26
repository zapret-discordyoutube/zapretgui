"""Состояние оркестратора для интерфейса: чистая функция без Qt и без ввода-вывода.

Раньше состояние угадывалось по тексту строк журнала («LOCKED:», «✓» …) и терялось:
страница, открытая после событий, показывала «ожидание», хотя соединения уже шли.
Теперь состояние считается из фактов, которые знает программа: запущен ли движок, когда
пришло последнее событие, сколько успехов, неудач и закреплений за сессию, сколько сайтов
закреплено в базе, была ли недавно смена DPI.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Status(str, Enum):
    STOPPED = "stopped"          # движок не запущен
    FAILED = "failed"            # не запустился (есть ошибка старта)
    WAITING = "waiting"          # запущен, соединений с сайтами ещё не было
    LEARNING = "learning"        # подбирает стратегии, закреплений ещё нет
    WORKING = "working"          # есть закреплённые сайты, обход идёт
    RELEARNING = "relearning"    # недавно сменился DPI или слетели закрепления
    PROVIDER = "provider"        # не открываются и сайты без обхода: дело в провайдере


# Как долго смена DPI или снятые закрепления считаются «недавними»
RELEARN_WINDOW_S = 120.0


@dataclass(frozen=True)
class Facts:
    running: bool
    start_error: str = ""
    events_total: int = 0            # событий за сессию (выбор, успех, неудача …)
    successes: int = 0
    failures: int = 0
    locks_session: int = 0           # закреплений за сессию
    locked_sites: int = 0            # закреплено в базе (в том числе с прошлых запусков)
    last_dpi_change_at: float = 0.0
    last_unlock_at: float = 0.0
    tunnel: str = ""                 # VPN-туннель, через который сейчас идут сайты
    provider_down_since: float = 0.0  # молчат и сайты, которым обход не нужен (orchestra.provider_watch)
    provider_page: str = ""          # сюда провайдер отправляет вместо сайтов: нет денег или нужен вход
    now: float = 0.0


@dataclass(frozen=True)
class StatusView:
    status: Status
    title: str
    detail: str


def status_of(facts: Facts) -> StatusView:
    if not facts.running:
        if facts.start_error:
            return StatusView(Status.FAILED, "Не запустился", facts.start_error)
        return StatusView(Status.STOPPED, "Остановлен", "Нажмите «Запустить»: оркестратор начнёт подбирать стратегии для сайтов, которые вы открываете")
    if facts.provider_page:
        return StatusView(Status.WAITING, "Провайдер показывает свою страницу", f"Вместо сайтов открывается {facts.provider_page}: похоже, закончились деньги на счёте или сеть просит войти. Обход тут не поможет: откройте эту страницу в браузере")
    if facts.provider_down_since:
        minutes = max(1, round((facts.now - facts.provider_down_since) / 60))
        return StatusView(Status.PROVIDER, "Сбой у провайдера", f"Похоже, дело не в Zapret: уже {minutes} мин не открываются даже сайты, которым обход не нужен. Менять настройки не нужно: перезагрузите роутер, а если не поможет, позвоните провайдеру")
    if facts.tunnel:
        return StatusView(Status.WORKING, "Работает", f"Включён VPN «{facts.tunnel}»: что идёт через него, обхода не требует. Для остальных соединений обход работает как обычно")
    recent = lambda t: t > 0 and facts.now - t <= RELEARN_WINDOW_S  # noqa: E731
    if recent(facts.last_dpi_change_at):
        return StatusView(Status.RELEARNING, "Переобучается", "Провайдер сменил блокировку: закрепления сброшены, стратегии подбираются заново")
    if facts.events_total == 0:
        if facts.locked_sites:
            return StatusView(Status.WORKING, "Работает", "Закреплённые сайты открываются со своей стратегией. Новых соединений пока не было")
        return StatusView(Status.WAITING, "Ждёт соединений", "Откройте сайт в браузере: оркестратор начнёт подбирать стратегию")
    if recent(facts.last_unlock_at):
        return StatusView(Status.RELEARNING, "Переобучается", "У части сайтов закреплённая стратегия перестала работать: подбирается новая")
    locked = max(facts.locked_sites, facts.locks_session)
    if locked:
        return StatusView(Status.WORKING, "Работает", "Закреплённые сайты открываются со своей стратегией, для новых сайтов она подбирается сама")
    return StatusView(Status.LEARNING, "Подбирает стратегии", "Пробует стратегии на сайтах, которые вы открываете; удачную закрепит после нескольких проверок подряд")


def provider_down_since(runner) -> float:
    ask = getattr(runner, "provider_down_since", None)
    return float(ask() or 0.0) if callable(ask) else 0.0


def facts_from(runner, *, locked_sites: int, now: float) -> Facts:
    """Факты из запущенного OrchestraRunner (только память, без диска)."""
    counts = dict(getattr(runner, "session_counts", {}) or {})
    last_dpi = float(getattr(runner, "last_dpi_change_at", 0.0) or 0.0)
    last_unlock = float(getattr(runner, "last_unlock_at", 0.0) or 0.0)
    running = bool(runner.is_running())
    return Facts(
        running=running,
        start_error="" if running else str(getattr(runner, "last_start_error", "") or ""),
        events_total=sum(counts.values()),
        successes=int(counts.get("success", 0)),
        failures=int(counts.get("fail", 0)),
        locks_session=int(counts.get("lock", 0)),
        locked_sites=int(locked_sites),
        last_dpi_change_at=last_dpi,
        last_unlock_at=last_unlock,
        tunnel=next(iter(dict(getattr(runner, "vpn_tunnels", {}) or {}).values()), ""),
        provider_page=str(getattr(runner, "provider_page", "") or ""),
        provider_down_since=provider_down_since(runner) if running else 0.0,
        now=now,
    )
