"""Толпа потоков у общего замка Python: заметить и на время вернуть обычный интервал переключения.

С 26.12.2026 короткий интервал (меньше миллисекунды) включён только на время сборки страницы (ui.gui_thread_priority.window_rush),
и второй поток этого файла обрывает его через четверть секунды. Раньше он был включён всегда, пока окно на экране. Цена
короткого интервала — в Windows ждущий замка поток не спит, а крутится. Когда потоки просто считают на Python, это выгодно всегда. Но если работа идёт
внутри библиотек на C, которые замок отдают редко (чтение сертификатов, TLS), десяток крутящихся потоков отбирает все ядра
у единственного работающего. Замер на win10, 4 ядра, Python 3.14, потоки читают хранилище сертификатов:

    потоков     окно ждёт замка на каждый шаг      сделано фоном в секунду
                короткий интервал   обычный        короткий   обычный
    4                  3 мс           3 мс            75         132
    8                 42 мс           8 мс            13         140
    16               387 мс          21 мс             5         139
    30              1088 мс          89 мс             4         118

Так программа занимала весь компьютер на минуту и дольше: отчёты 2026-12-24, 612 остановок у 142 человек. Сторож дважды в
секунду меряет, сколько сам ждёт замка. Ждёт долго, и при этом программа заняла больше ядер, чем Python способен
использовать, — интервал становится обычным, ждущие засыпают, а в журнале остаётся, кто толпился.
"""

from __future__ import annotations

import collections
import os
import sys
import threading
import time
from collections.abc import Callable

from ui.gui_thread_priority import RUSH_LIMIT_S, end_long_rush, rush_number, rush_started, set_lock_crowded, window_wants_priority

TICK_S = 0.5
WAIT_LIMIT_S = 0.02
# Задержки идут рывками: то замок достаётся сразу, то через секунду. Судим по среднему из накопленных замеров.
SAMPLES = 5
KEEP_SAMPLES = 20
# Одного такого ожидания уже достаточно: следующие замеры в толпе сами заняли бы по секунде.
SURE_WAIT_S = SAMPLES * WAIT_LIMIT_S
# Python-код занимает не больше одного ядра; всё, что заметно выше, — крутящиеся в ожидании потоки
CORES_LIMIT = 1.8
HOLD_S = (3.0, 6.0, 12.0)
# толпа разошлась, если столько секунд при коротком интервале замок достаётся сразу
CALM_S = 5.0
_PLACES = 6


def lock_wait() -> float:
    """Сколько этот поток ждёт замок Python: sleep(0) отдаёт его и тут же просит назад."""
    started = time.perf_counter()
    time.sleep(0)
    return time.perf_counter() - started


def busy_places() -> str:
    """Где сейчас потоки, которые не ждут работы: «fetch.py:_opener ×14, ssl.py:do_handshake ×3»."""
    from log.live_stack import all_thread_places
    from log.pause_facts import WAITING_FUNCTIONS

    own = threading.get_ident()
    found: collections.Counter = collections.Counter()
    for ident, places in all_thread_places(12).items():
        if ident == own or not places or places[0][2] in WAITING_FUNCTIONS:
            continue
        # верх стека обычно внутри ssl или socket; кто его позвал, видно по первой функции самой программы
        ours = next((p for p in places if not _library(p[0])), places[0])
        found[f"{os.path.basename(ours[0])}:{ours[2]}"] += 1
    return ", ".join(name + (f" ×{n}" if n > 1 else "") for name, n in found.most_common(_PLACES))


def _library(file_name: str) -> bool:
    """В собранной программе путь короткий: «ssl.py», «requests\\adapters.py», «zapret_update\\fetch.py»."""
    path = file_name.replace("\\", "/")
    return "/" not in path or path.startswith(("<", _STDLIB)) or not _LIBRARIES.isdisjoint(path.split("/"))


_STDLIB = os.path.dirname(os.__file__).replace("\\", "/") + "/"
_LIBRARIES = frozenset({"site-packages", "requests", "urllib3", "urllib", "http", "concurrent", "asyncio", "certifi"})


class CrowdGuard:
    """Один шаг сторожа; часы, замер ожидания и журнал подставляются в тестах."""

    def __init__(self, *, log: Callable[[str], None], wait: Callable[[], float] = lock_wait,
                 cpu: Callable[[], float] = time.process_time, clock: Callable[[], float] = time.perf_counter,
                 set_crowded: Callable[[bool], None] = set_lock_crowded, places: Callable[[], str] = busy_places,
                 cores: int | None = None) -> None:
        self._log, self._wait, self._cpu, self._clock = log, wait, cpu, clock
        self._set_crowded, self._places = set_crowded, places
        self._cores = cores or os.cpu_count() or 1
        self._limit = min(CORES_LIMIT, 0.75 * self._cores)
        self._before = (clock(), cpu())
        self._until: float | None = None  # до какого момента интервал обычный
        self._first: float | None = None  # начало толпы
        self._last = 0.0                  # когда её видели в последний раз
        self._holds = 0
        self._waits: collections.deque[float] = collections.deque(maxlen=KEEP_SAMPLES)

    def step(self, late: float = 0.0) -> None:
        """``late`` — насколько позже срока сторож проснулся: это тоже ожидание замка."""
        now = self._clock()
        if self._until is not None:
            if now < self._until:
                return
            self._until = None
            self._last = now
            self._set_crowded(False)
            self._before = (now, self._cpu())
            return
        cpu = self._cpu()
        used = (cpu - self._before[1]) / max(1e-3, now - self._before[0])
        self._before = (now, cpu)
        if used < self._limit:
            self._waits.clear()
            self._quiet(now)
            return
        longest = late
        for _ in range(SAMPLES):
            if longest >= SURE_WAIT_S:
                break
            self._waits.append(self._wait())
            longest = max(longest, self._waits[-1])
        wait = longest if longest >= SURE_WAIT_S else sum(self._waits) / len(self._waits)
        if wait >= WAIT_LIMIT_S:
            self._crowd(self._clock(), wait, used)
        else:
            self._quiet(now)

    def _quiet(self, now: float) -> None:
        if self._first is not None and now - self._last >= CALM_S:
            self._log(f"Толпа потоков разошлась: длилась {self._last - self._first:.0f} с.")
            self._first, self._holds = None, 0

    def _crowd(self, now: float, wait: float, used: float) -> None:
        self._set_crowded(True)
        self._waits.clear()
        # срок считается после переключения: сам замер в толпе мог занять секунды
        self._until = now + HOLD_S[min(self._holds, len(HOLD_S) - 1)]
        self._holds += 1
        self._last = now
        if self._first is None:
            self._first = now
            self._log(f"Слишком много потоков работает сразу: окно ждёт своей очереди до {wait * 1000:.0f} мс на каждый шаг, "
                      f"программа заняла {used:.1f} ядра из {self._cores}. Ждущие потоки усыплены, пока толпа не разойдётся. "
                      f"Чем заняты потоки: {self._places() or 'не видно'}")

    def rest(self) -> None:
        """Окно ушло с экрана: интервал и так обычный."""
        if self._until is not None:
            self._until = None
            self._set_crowded(False)
        self._first, self._holds, self._before = None, 0, (self._clock(), self._cpu())
        self._waits.clear()


def _write(text: str) -> None:
    from log.log import log

    log(text, "INFO")


_never = threading.Event()


def _pause(seconds: float) -> None:
    """time.sleep заводит в Windows таймер; когда ресурсов на него нет (WinError 1450), ждём на замке: без сторожа нельзя."""
    try:
        time.sleep(seconds)
    except OSError:
        _never.wait(seconds)


def _loop() -> None:
    guard = CrowdGuard(log=_write)
    while True:
        if not window_wants_priority.is_set():
            guard.rest()
            window_wants_priority.wait()
        due = time.perf_counter() + TICK_S
        _pause(TICK_S)
        try:
            guard.step(max(0.0, time.perf_counter() - due))
        except Exception as exc:
            _write(f"Сторож толпы потоков пропустил шаг: {exc}")
            _pause(60)


def _limit_rushes() -> None:
    """Сборка страницы берёт замок без ожидания (ui.gui_thread_priority.window_rush); дольше четверти секунды это вредно."""
    while True:
        rush_started.wait()
        number = rush_number()
        _pause(RUSH_LIMIT_S)
        if number and rush_number() == number:
            end_long_rush(number)
            while rush_number() == number:
                _pause(0.02)


_started = False


def start_crowd_guard() -> bool:
    """Только Windows: на Linux ждущий замка поток спит и при коротком интервале."""
    global _started
    if _started or sys.platform != "win32":
        return False
    _started = True
    threading.Thread(target=_loop, name="python-lock-crowd", daemon=True).start()
    threading.Thread(target=_limit_rushes, name="window-rush-limit", daemon=True).start()
    return True


__all__ = ["CrowdGuard", "busy_places", "lock_wait", "start_crowd_guard"]
