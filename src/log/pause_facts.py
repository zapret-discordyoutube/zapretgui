"""Почему стояла вся программа: замеры процессора и памяти и снимок потоков, снятый во время остановки.

Когда вместе с окном стоят и фоновые потоки, питоновский сторож сам не работает и видит только, что время прошло.
Причин три, и лечатся они по-разному:

* поток держал общий замок Python (GIL) и ждал чего-то снаружи;
* поток держал замок и считал;
* программу не пускала к процессору сама Windows: не хватало процессора, памяти или диска.

Отличает их снимок faulthandler: его пишет нативный поток без замка, поэтому он есть в первых двух случаях и отсутствует
в третьем. До 2026-12-22 файл снимка оставался на компьютере пользователя, и 120 таких остановок из 626 отчётов о
зависании не объяснялись ничем.
"""

from __future__ import annotations

import functools
import re
import sys
import time
from dataclasses import dataclass

# Снимок снимается через 8 секунд после последнего удара окна; короче этой остановки его отсутствие ничего не значит.
SNAPSHOT_EXPECTED_S = 10.0
CPU_SHORT_PERCENT = 85.0
# потоки при коротком интервале переключения крутятся в ожидании замка (ui.python_lock_crowd): Python-код столько не занимает
CROWD_CORES = 1.5
DISK_BUSY_PERCENT = 70.0
MEMORY_SHORT_PERCENT = 90
# возврат выгруженной программы — около 11 000 обращений (замер на win10, platforms.windows.working_set)
PAGING_FAULTS = 5000
# одно чтение возвращает до 256 КБ. Обращений много, а чтений почти нет — память не возвращалась, а выдавалась заново:
# отчёт 22.0.1.96, 10049 обращений и 21 чтение, а журнал писал «Windows убрала память программы на диск»
PAGES_PER_READ = 64
_FRAMES_SHOWN = 3
_FRAMES_RE = re.compile(r'^\s+File "', re.MULTILINE)
HELD_FROM_OUTSIDE = "программу придержали снаружи"
KASPERSKY = "Kaspersky"
# 22.0.1.108, 2026-12-25: 0.0 с процессора и 12–148 обращений за памятью за 4–5 с остановки, у всех в фоне, без нажатий
IDLE_CPU_SHARE = 0.05
IDLE_FAULTS_PER_S = 100
_THREADS_SHOWN = 14
# вершина стека потока, который просто ждёт своей очереди
WAITING_FUNCTIONS = frozenset({"wait", "get", "sleep", "select", "_worker", "run_forever", "_run_once", "wait_fn", "_readerthread",
                               "accept"})  # accept: the listener of zapret-cli waits for a caller
_THREAD_RE = re.compile(r"^(?:Current thread|Thread) (0x[0-9a-fA-F]+)(?: \[([^\]]*)\])? \(most recent call first\)")
_FRAME_RE = re.compile(r'^\s+File "([^"]*)", line (\d+) in (.+)$')


@dataclass(frozen=True)
class Reading:
    """Показания счётчиков в один момент; None — система не сказала."""

    process_cpu: float
    system_idle: float | None = None
    system_total: float | None = None
    memory_percent: int | None = None
    page_faults: int | None = None
    # диск, на котором лежит программа: его часы, простой, число чтений и время на них
    disk_clock: float | None = None
    disk_idle: float | None = None
    disk_reads: int | None = None
    disk_read_time: float | None = None
    disk_writes: int | None = None
    disk_write_time: float | None = None
    disk_written: int | None = None


_latest: tuple[float, Reading] | None = None


def read() -> Reading:
    """Снять показания; они остаются для latest(). Вопрос драйверу занятого диска ждёт этот диск: только фоновый поток."""
    from platforms.windows.disk_load import disk_counters
    from platforms.windows.system_load import system_load

    global _latest
    reading = Reading(time.process_time(), **system_load(), **disk_counters(sys.executable))
    _latest = (time.monotonic(), reading)
    return reading


def latest() -> tuple[float, Reading] | None:
    """(когда снято, показания) последнего read(); None — ещё никто не снимал. Не ждёт ничего, можно из потока окна."""
    return _latest


@functools.lru_cache(maxsize=1)
def _disk_kind() -> str:
    from platforms.windows.disk_load import disk_kind

    return disk_kind(sys.executable)


def _disk(before: Reading, after: Reading) -> tuple[str, float | None]:
    """(что делал диск программы, насколько он был занят)."""
    if None in (before.disk_clock, after.disk_clock, before.disk_idle, after.disk_idle):
        return "", None
    clock = after.disk_clock - before.disk_clock
    if clock <= 0:
        return "", None
    busy = max(0.0, min(100.0, 100.0 * (1.0 - (after.disk_idle - before.disk_idle) / clock)))
    text = f"{_disk_kind() or 'диск'} программы занят на {busy:.0f} %"
    reads = (after.disk_reads or 0) - (before.disk_reads or 0)
    if reads > 0:
        spent = max(0.0, (after.disk_read_time or 0.0) - (before.disk_read_time or 0.0))
        text += f", чтений {reads} по {spent * 1000 / reads:.1f} мс"
    writes = (after.disk_writes or 0) - (before.disk_writes or 0)
    if writes > 0:
        spent = max(0.0, (after.disk_write_time or 0.0) - (before.disk_write_time or 0.0))
        size = max(0, (after.disk_written or 0) - (before.disk_written or 0)) / (1 << 20)
        text += f", записей {writes} по {spent * 1000 / writes:.1f} мс ({size:.0f} МБ)"
    return text, busy


def _disk_work(before: Reading, after: Reading) -> tuple[int | None, bool]:
    """(сколько было чтений, занят ли диск больше записью, чем чтением)."""
    if None in (before.disk_reads, after.disk_reads):
        return None, False
    read_time = (after.disk_read_time or 0.0) - (before.disk_read_time or 0.0)
    write_time = (after.disk_write_time or 0.0) - (before.disk_write_time or 0.0)
    return max(0, after.disk_reads - before.disk_reads), write_time > read_time


def thread_lines(dump: str, names: dict[int, str] | None = None) -> list[str]:
    """Снимок faulthandler — по строке на поток: где он стоял. Ждущие своей очереди потоки пропущены.

    ``names`` — номер потока → имя: у потока окна имени в снимке нет, и в журнале он стоял как «0x00003034»."""
    known = {f"0x{ident:08x}": name for ident, name in (names or {}).items()}
    named = set(known.values())
    threads: list[tuple[str, list[str], str]] = []
    for line in dump.splitlines():
        head = _THREAD_RE.match(line)
        if head:
            threads.append((known.get(f"0x{int(head[1], 16):08x}") or (head[2] or "").strip() or head[1], [], ""))
            continue
        frame = _FRAME_RE.match(line)
        if frame and threads:
            name, places, top = threads[-1]
            if len(places) < _FRAMES_SHOWN:
                file = "/".join(frame[1].replace("\\", "/").split("/")[-2:])
                places.append(f"{file}:{frame[2]} {frame[3]}")
            threads[-1] = (name, places, top or frame[3].strip())
    # поток окна виден всегда: до 22.0.1.108 он пропадал из журнала, если сам ждал, а стояла из-за этого вся программа
    # и стоит первым: в снимке он последний, и в длинном списке его съедало «… и ещё потоков» (отчёты 22.0.1.134)
    threads.sort(key=lambda thread: thread[0] not in named)
    lines = [f"  {name}: {' ← '.join(places)}" for name, places, top in threads
             if places and (top not in WAITING_FUNCTIONS or name in named)]
    more = len(lines) - _THREADS_SHOWN
    return lines[:_THREADS_SHOWN] + ([f"  … и ещё потоков: {more}"] if more > 0 else [])


def window_place(dump: str, window: int | None) -> str:
    """Где во время остановки стоял поток окна: «iconic_font:load_font». Он чаще всех держит общий замок внутри Qt, а в базу
    отчётов из строки журнала попадают только первые слова."""
    if window is None:
        return ""
    mine = False
    for line in dump.splitlines():
        head = _THREAD_RE.match(line)
        if head:
            mine = int(head[1], 16) == window
            continue
        frame = _FRAME_RE.match(line) if mine else None
        if frame:
            module = frame[1].replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".py")
            return "внутри Qt или Windows" if (module, frame[3].strip()) == ("entry", "main") else f"{module}:{frame[3].strip()}"
    return ""


def _nobody_worked(dump: str) -> bool:
    """В снимке есть потоки программы, и каждый ждал своей очереди."""
    tops = re.findall(r"\(most recent call first\):\s+File \"[^\"]*\", line \d+ in (.+)", dump)
    return bool(tops) and all(top.strip() in WAITING_FUNCTIONS for top in tops)


def _measured(busy: float | None, faults: int | None, disk: float | None, memory: int | None,
              reads: int | None = None, writing: bool = False) -> tuple[str, str]:
    """Что говорят сами замеры, без снимка потоков; пусто — ничего. До 22.0.1.97 рядом с «причина не видна» стояло
    «компьютер занят на 100 %, память занята на 93 %»."""
    if busy is not None and busy >= CPU_SHORT_PERCENT:
        return "не хватало процессора", "процессор был занят другими программами"
    if disk is not None and disk >= DISK_BUSY_PERCENT:
        if writing:
            return "диск был занят записью", "диск был занят записью, и всё остальное ждало очереди к нему"
        return "программа ждала диск", "диск был занят, и Windows не успевала прочитать с него нужное"
    if faults is not None and faults >= PAGING_FAULTS and (reads is None or reads * PAGES_PER_READ >= faults):
        return "память возвращалась с диска", "Windows убрала память программы на диск и возвращала её"
    if memory is not None and memory >= MEMORY_SHORT_PERCENT:
        return "не хватало памяти", "свободной памяти почти не было: скорее всего, Windows освобождала её для других программ"
    return "", ""


def _stopped_from_outside(busy: float | None, faults: int | None, *measured) -> tuple[str, str]:
    """Стоял даже нативный поток: что из этого подтверждают замеры. 2026-12-22, 30 с при занятом на 1 % процессоре:
    журнал всё равно называл первой причиной нехватку процессора."""
    stopped = "стоял даже сторож Windows внутри программы: "
    short, why = _measured(busy, faults, *measured)
    if short:
        return short, stopped + why
    if busy is not None and faults is not None:
        return HELD_FROM_OUTSIDE, (
            stopped + "процессор был свободен, память с диска не возвращалась, значит, программу придержали антивирус, "
            "режим экономии Windows или другая программа")
    return "программу остановила Windows", (
        stopped + "компьютеру не хватало процессора, памяти или диска, либо программу придержал антивирус")


def load_text(before: Reading, after: Reading) -> str:
    """Чем были заняты программа и компьютер между двумя замерами."""
    return ", ".join(_load(before, after)[0])


def _load(before: Reading, after: Reading) -> tuple[list[str], float, float | None, int | None]:
    used = max(0.0, after.process_cpu - before.process_cpu)
    facts, busy = [f"программа заняла процессор на {used:.1f} с"], None
    if None not in (before.system_total, after.system_total, before.system_idle, after.system_idle):
        total = after.system_total - before.system_total
        if total > 0:
            busy = max(0.0, min(100.0, 100.0 * (1.0 - (after.system_idle - before.system_idle) / total)))
            facts.append(f"весь компьютер был занят на {busy:.0f} %")
    if after.memory_percent is not None:
        facts.append(f"память занята на {after.memory_percent} %")
    faults = None if None in (before.page_faults, after.page_faults) else max(0, after.page_faults - before.page_faults)
    if faults is not None:
        facts.append(f"обращений за памятью {faults}")
    disk = _disk(before, after)[0]
    if disk:
        facts.append(disk)
    return facts, used, busy, faults


def disk_waits() -> int | None:
    """Сколько раз с запуска программа ждала чтения своей памяти с диска; None — не Windows."""
    from platforms.windows.disk_load import pages_read_from_disk

    return pages_read_from_disk()


def program_table():
    """Все программы компьютера сейчас; None — не Windows. Имена заняли бы лишнее: разбор только при остановке."""
    from platforms.windows.disk_load import process_table

    return process_table()


def busiest_programs(before, after) -> str:
    """Кто между двумя program_table() занял процессор и диск."""
    from platforms.windows.disk_load import busiest

    return busiest(before, after)


def antivirus_name() -> str:
    """Какой антивирус работает: по нему видно, один ли он у всех, чью программу придерживают."""
    try:
        from winws_runtime.health.antivirus_detection import _detect_active_antivirus

        return str(_detect_active_antivirus() or "не найден")
    except Exception:
        return ""


START_LASTS_S = 120.0
_LIBRARIES_SHOWN = 8


def start_words(seconds: float) -> str:
    """Остановка при запуске: что в это время подключалось, впервые ли запущена версия и какой антивирус; иначе пусто.

    Отчёты 22.0.1.108–123: окно стояло 3–8 с при свободном процессоре, каждый раз в другом месте, а первый запрос в сеть
    длился ровно столько же. Замок загрузчика Windows, проверка файлов или сеть — по журналу было не отличить."""
    try:
        from platforms.windows import library_check, read_ahead

        age = read_ahead.since_start()
        if age is None or age - seconds > START_LASTS_S:
            return ""
        names = read_ahead.loaded_within(seconds + 0.5)
        more = f" и ещё {len(names) - _LIBRARIES_SHOWN}" if len(names) > _LIBRARIES_SHOWN else ""
        facts = [f"с {max(0.0, age - seconds):.0f}-й секунды запуска", library_check.state(),
                 "подключились " + ", ".join(names[:_LIBRARIES_SHOWN]) + more if names
                 else "новых библиотек не подключалось" if read_ahead.is_watching() else "",
                 f"антивирус: {antivirus_name()}"]
        return ", ".join(fact for fact in facts if fact)
    except Exception:
        return ""


_held_listener = None
_held_early: tuple[str, float] | None = None  # остановка при запуске: сказать о ней было ещё некому


def on_held(listener) -> None:
    """Кому говорить об остановках снаружи: listener(антивирус, секунд). О самой долгой, что уже была, говорится сразу."""
    global _held_listener, _held_early
    _held_listener, early, _held_early = listener, _held_early, None
    if early is not None and listener is not None:
        listener(*early)


def tell_held(antivirus: str, seconds: float) -> None:
    global _held_early
    if _held_listener is not None:
        _held_listener(antivirus, seconds)
    elif _held_early is None or seconds > _held_early[1]:
        _held_early = (antivirus, seconds)


def _antivirus_words() -> str:
    name = antivirus_name()
    return f"; антивирус: {name}" if name else ""


def _did_nothing(gap: float, used: float, faults: int | None) -> bool:
    """Программа не считала и не трогала память: свой поток, занявший замок, хоть что-то из этого делает."""
    return used <= gap * IDLE_CPU_SHARE and faults is not None and faults <= gap * IDLE_FAULTS_PER_S


def _woke_first(dump: str) -> bool:
    """Снимок снят в миг пробуждения: окно уже ожило и перевзводит сам сторожевой таймер (отчёты 22.0.1.95).

    Стояла тогда вся программа вместе с таймером, а его поток опоздал с записью: виноватого потока в снимке нет."""
    return bool(re.search(r"\(most recent call first\):\s+File \"[^\"]*thread_dump\.py\", line \d+ in arm\b", dump))


def verdict(gap: float, before: Reading, after: Reading, dump: str, waits: int | None = None, others: str = "",
            start: str = "", expected: bool = True) -> tuple[str, str]:
    """(коротко для автоотчёта, фраза для журнала). ``waits`` — ответ disk_waits(), ``others`` — кто занимал компьютер,
    ``start`` — ответ start_words(): стоит первым, длинный хвост строки до базы отчётов не доходит. ``expected`` — вышел ли за
    эту остановку срок запасного таймера: не вышел — снимка и не должно быть, винить кого-то снаружи рано."""
    facts, used, busy, faults = _load(before, after)
    if start:
        facts.insert(0, start)
    if waits is not None:
        facts.append(f"страниц программы, поднятых из файлов с запуска (с диска или из кэша Windows): {waits}")
    if others:
        facts.append(others)
    disk = _disk(before, after)[1]
    measured = (disk, after.memory_percent, *_disk_work(before, after))
    if used >= gap * CROWD_CORES:
        short, why = "потоки толпились у общего замка", "слишком много потоков работало сразу, и они мешали друг другу"
    elif _woke_first(dump) or dump.strip() and not _FRAMES_RE.search(dump):
        # снимок начат, но ни одного места в коде в нём нет: нативный поток-таймер сам стоял и проснулся вместе со всеми.
        # До 22.0.1.109 такая строка винила «один поток», и причину искали внутри программы (отчёты 22.0.1.98–108)
        short, why = _stopped_from_outside(busy, faults, *measured)
        why += _antivirus_words() if short == HELD_FROM_OUTSIDE else ""
    elif dump.strip():
        if used >= gap * 0.5:
            short, why = "поток считал и не отдавал управление", "один поток считал без остановки и не давал работать остальным"
        elif disk is not None and disk >= DISK_BUSY_PERCENT:
            what = "очереди к диску, занятому записью," if measured[3] else "чтения с диска"
            short, why = "программа ждала диск", f"поток ждал {what} и не давал работать остальным"
        elif _nobody_worked(dump):
            short, why = ("загрузчик Windows был занят", "все потоки программы ждали: обычно в это время антивирус проверяет "
                          "загружаемую библиотеку, и Windows не даёт начать новые потоки")
        elif busy is not None and busy >= CPU_SHORT_PERCENT and _did_nothing(gap, used, faults):
            # 15 с при занятом на 100 % компьютере и 0.0 с у программы: ни одному её потоку не дали процессора
            short, why = _measured(busy, faults, *measured)
        else:
            short, why = "поток ждал и не отдавал управление", "один поток чего-то ждал и не давал работать остальным"
    elif gap >= SNAPSHOT_EXPECTED_S and expected:
        short, why = _stopped_from_outside(busy, faults, *measured)
    elif not (measured_why := _measured(busy, faults, *measured))[0] and _did_nothing(gap, used, faults):
        short = HELD_FROM_OUTSIDE
        why = ("программа в это время ничего не делала, диск и процессор были свободны: скорее всего, её придержали Windows, "
               f"антивирус или защита игры{_antivirus_words()}")
    elif not measured_why[0] and used < gap * 0.35 and antivirus_name() == KASPERSKY:
        # 25–26.12.2026: необъяснимые остановки у 20 из 147 людей с Kaspersky и у 13 из 1741 с одним Defender
        short, why = HELD_FROM_OUTSIDE, "диск и процессор были свободны; скорее всего, программу проверял Kaspersky"
    else:
        short, why = measured_why
        short, why = short or "причина не видна", f"{'остановка короткая, снимка' if gap < SNAPSHOT_EXPECTED_S else 'снимка'} потоков нет{', но ' + why if why else ''}"
    return short, f"{why} ({', '.join(facts)})"


# Причины вне программы: компьютеру не хватило процессора, диска или памяти. Исправлять в программе нечего, в списке ошибок
# такая остановка только прятала настоящие (22.0.1.104: 14 видов строк из 20 верхних).
OUTSIDE_CAUSES = frozenset({"не хватало процессора", "диск был занят записью", "программа ждала диск",
                            "память возвращалась с диска", "не хватало памяти", HELD_FROM_OUTSIDE})


def note_event(name: str, result: str, seconds: float, **fields) -> None:
    """Счёт остановок для базы отчётов: сколько их, по какой причине и как долго — без отдельной ошибки на каждую."""
    try:
        from reports.public import submit_feature

        submit_feature("ui", name, result, ms=seconds * 1000.0, **fields)
    except Exception:
        pass


def engine_words(gap: float) -> str:
    """Стоял ли в те же секунды движок обхода: он отдельный процесс, вместе с программой его останавливает только Windows."""
    from log import machine_pauses

    machine_pauses.PAUSES.program_stood(gap)
    late = machine_pauses.PAUSES.engine_near(gap)
    return f". В те же секунды стоял и движок обхода ({late:.1f} с): Windows остановила не только программу".replace(
        f"{late:.1f}", f"{late:.1f}".replace(".", ",")) if late else ""


def busy_percents(before: Reading, after: Reading) -> tuple[float | None, float | None]:
    """(насколько был занят процессор всего компьютера, насколько — диск программы) между двумя замерами."""
    return _load(before, after)[2], _disk(before, after)[1]


def outside_cause(seconds: float, before: Reading | None, after: Reading | None) -> str:
    """Что вне программы держало окно эти секунды; пусто — виновата сама программа или замеров нет."""
    if before is None or after is None or before is after:
        return ""
    _facts, used, busy, faults = _load(before, after)
    if used >= seconds * 0.5:
        return ""
    return _measured(busy, faults, _disk(before, after)[1], after.memory_percent, *_disk_work(before, after))[0]


__all__ = ["HELD_FROM_OUTSIDE", "KASPERSKY", "OUTSIDE_CAUSES", "Reading", "antivirus_name", "on_held", "tell_held", "SNAPSHOT_EXPECTED_S", "WAITING_FUNCTIONS", "busiest_programs", "busy_percents", "engine_words", "disk_waits", "load_text", "note_event", "outside_cause", "program_table",
           "read", "thread_lines", "verdict", "window_place"]
