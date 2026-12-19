"""Кто тратит процессор в главном потоке программы — замер прямо на ПК человека, без перезапуска (2026-12-19).

На ПК владельца главный поток Zapret.exe съедал ~4 с процессора за 15 с, даже когда окно стояло позади других
окон, а все прочие потоки вместе — меньше 1 с. Включать встроенные диагностики можно было только переменной окружения
и перезапуском. Здесь постоянный сторож: раз в минуту он смотрит, сколько процессора за эту минуту ушло главному
потоку; если больше LIMIT, он MEASURE_S секунд (SAMPLE_HZ раз в секунду) отмечает, какая функция Python сейчас
выполняется в главном потоке, и пишет в журнал строку «[GUI CPU]» с самыми частыми местами. «Qt без Python» —
главный поток занят внутри Qt (перерисовка, стили) без кода программы. Не чаще раза в REPEAT_S.
"""

from __future__ import annotations

import collections
import os
import sys
import threading
import time

LIMIT = 0.15          # доля одного ядра за минуту
CHECK_S = 60.0
MEASURE_S = 8.0
SAMPLE_HZ = 100
REPEAT_S = 30 * 60
TOP = 10
_IDLE_FUNCS = {"exec", "exec_", "_exec", "run_event_loop", "_run_app"}


def _main_thread_cpu(proc, native_id: int) -> float | None:
    try:
        for thread in proc.threads():
            if int(thread.id) == int(native_id):
                return float(thread.user_time) + float(thread.system_time)
    except Exception:
        return None
    return None


def _site(frame) -> str:
    code = frame.f_code
    return f"{os.path.basename(code.co_filename)}:{code.co_name}:{frame.f_lineno}"


def _key(frame) -> str:
    """Самая глубокая функция программы и две выше неё; пусто — главный поток в цикле событий Qt."""
    chain = []
    while frame is not None and len(chain) < 3:
        chain.append(frame)
        frame = frame.f_back
    if not chain:
        return ""
    if chain[0].f_code.co_name in _IDLE_FUNCS:
        return ""
    return " ← ".join(_site(f) for f in chain)


def sample_main_thread(seconds: float = MEASURE_S, hz: int = SAMPLE_HZ, *, frames=sys._current_frames) -> tuple[int, collections.Counter]:
    main_ident = threading.main_thread().ident
    counts: collections.Counter = collections.Counter()
    total = 0
    step = 1.0 / max(1, hz)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        frame = frames().get(main_ident)
        total += 1
        counts[_key(frame) if frame is not None else ""] += 1
        time.sleep(step)
    return total, counts


def report_text(share: float, state: str, total: int, counts: collections.Counter) -> str:
    busy = total - counts.get("", 0)
    lines = [f"[GUI CPU] главный поток занял {share * 100:.0f}% ядра за минуту (окно: {state}); где он был "
             f"({total} замеров): в коде программы {busy * 100 // max(1, total)}%, в цикле Qt (ожидание или "
             f"перерисовка без кода программы) {counts.get('', 0) * 100 // max(1, total)}%"]
    for key, n in counts.most_common(TOP + 1):
        if key:
            lines.append(f"  {n * 100 / max(1, total):5.1f}%  {key}")
    return "\n".join(lines[: TOP + 1])


def _state() -> str:
    try:
        from core.runtime.presence import window_shown

        shown = window_shown()
        return "на экране" if shown else ("свёрнуто или в трее" if shown is False else "ещё не показывалось")
    except Exception:
        return "?"


def _loop() -> None:
    try:
        import psutil
    except Exception:
        return
    from log.log import log

    proc = psutil.Process()
    native_id = threading.main_thread().native_id
    last_cpu = _main_thread_cpu(proc, native_id)
    last_t = time.monotonic()
    last_report = -1e9
    while True:
        time.sleep(CHECK_S)
        cpu = _main_thread_cpu(proc, native_id)
        now = time.monotonic()
        if cpu is None or last_cpu is None:
            last_cpu, last_t = cpu, now
            continue
        share = (cpu - last_cpu) / max(1e-3, now - last_t)
        last_cpu, last_t = cpu, now
        if share < LIMIT or now - last_report < REPEAT_S:
            continue
        last_report = now
        try:
            total, counts = sample_main_thread()
            log(report_text(share, _state(), total, counts), "INFO")
        except Exception as exc:
            log(f"[GUI CPU] замер не удался: {exc}", "DEBUG")
        last_cpu, last_t = _main_thread_cpu(proc, native_id), time.monotonic()


def start_gui_cpu_sampler() -> bool:
    if os.environ.get("ZAPRET_GUI_CPU_SAMPLER", "1").strip() in {"0", "false", "no", "off"}:
        return False
    threading.Thread(target=_loop, name="gui-cpu-sampler", daemon=True).start()
    return True
