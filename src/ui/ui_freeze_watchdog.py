"""Наблюдатель за отзывчивостью интерфейса.

Заблокированный GUI-поток не оставляет следов: приложение просто перестаёт
рисовать, Windows показывает «программа не отвечает», а в логе — пустой
промежуток. Чтобы такие случаи диагностировались по обычному логу, а не
подключением профилировщика к чужому процессу, здесь измеряется задержка
event loop и при блокировке пишется стек GUI-потока.

Механика: таймер в GUI-потоке обновляет отметку времени, фоновый поток
сравнивает её с текущим временем. Разрыв больше порога — заморозка.

Наблюдение трёхслойное, потому что зависания бывают разной тяжести:

* короткая блокировка — строка в логе со стеком GUI-потока;
* долгая (`THREAD_DUMP_MIN_SECONDS`) — файл со стеками всех потоков рядом с
  крэш-логами: виновник обычно виден именно в чужом потоке;
* дедлок — сторожевой таймер `faulthandler` в нативном потоке. Он не берёт GIL
  и потому пишет стеки даже там, где этот наблюдатель уже не выполнится:
  правка QWidget из фонового потока на Windows уходит в `SendMessage` оконному
  потоку, который не может ответить, пока вызывающий держит GIL.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal

from log import pause_facts
from log.live_stack import all_thread_places, format_places, thread_places
from log.pulse import Pulse
from utils.hidden_errors import hidden_error

HEARTBEAT_INTERVAL_MS = 500
FREEZE_THRESHOLD_SECONDS = 2.0
# Пока интерфейс стоит, стек снимается повторно: длинная блокировка обычно
# проходит несколько стадий, и первая из них не самая интересная.
FREEZE_REPEAT_SECONDS = 10.0
# Отдельный порог для файлов: короткие подвисания случаются штатно, и дамп
# всех потоков на каждое из них засорил бы папку крэш-логов.
THREAD_DUMP_MIN_SECONDS = 5.0
# Таймаут дедлок-уровня. Заметно больше порога заморозки: сюда должны попадать
# только эпизоды, из которых интерфейс сам не вышел.
HARD_FREEZE_DUMP_SECONDS = 8.0
# Зависание дольше этого уходит журналом в автоотчёт (reports, не чаще раза в 6 часов)
FREEZE_REPORT_S = 8.0
# Наблюдатель просыпается каждые полсекунды. Если он сам молчал дольше этого, стояло не окно, а вся программа.
SELF_GAP_SECONDS = 4.0
# Опоздание наблюдателя короче прошлого порога: программа постояла, но недолго. Окну эти секунды не засчитываются: проснувшись
# раньше него, наблюдатель писал «окно не отвечало» (22.0.1.128–133: 72 заморозки «внутри Windows» из 189 замечены с опозданием).
SHORT_GAP_SECONDS = 1.5
# Живое окно отвечает на вопрос за миг. Два таких ответа подряд, пока таймер молчит, — опаздывает таймер, а не окно.
QUICK_ANSWER_SECONDS = 0.4
QUICK_ANSWERS_ENOUGH = 2
TIMERS_LATE = "окно отвечало, опаздывали только таймеры Windows"
# Замеров за последние шесть секунд хватает, чтобы посчитать заморозку с её начала.
READINGS_KEPT = 12
# Таблица всех программ обновляется раз в столько секунд (около 7 мс в фоновом потоке): после остановки она говорит, кто
# занял процессор и диск.
PROGRAMS_EVERY_SECONDS = 20.0
# Столько загрузчик библиотек Windows должен быть занят подряд, чтобы об этом была строка в журнале.
LOADER_PAUSE_SECONDS = 2.0
OWN_WAIT_SECONDS = 0.5  # столько взвод запасного таймера держал всю программу — это уже заметно
# Сон без отметки в часах Windows (современный режим ожидания приостанавливает программы, а не компьютер)
SUSPENDED_GAP_SECONDS = 120.0


def _engine_words(gap: float) -> str:
    """Стоял ли в те же секунды движок обхода: он отдельный процесс, вместе с программой его останавливает только Windows."""
    from log import machine_pauses

    machine_pauses.PAUSES.program_stood(gap)
    late = machine_pauses.PAUSES.engine_near(gap)
    return f". В те же секунды стоял и движок обхода ({late:.1f} с): Windows остановила не только программу".replace(
        f"{late:.1f}", f"{late:.1f}".replace(".", ",")) if late else ""


def _slept_seconds() -> float | None:
    from platforms.windows.sleep_time import slept_seconds

    return slept_seconds()


def _format_gui_stack() -> str:
    """Стек GUI-потока на момент вызова (снимается из фонового потока)."""
    from core.background.ui_thread_guard import gui_thread_id

    thread_id = gui_thread_id()
    if thread_id is None:
        return "GUI-поток не помечен"
    try:
        places = thread_places(thread_id)
        lines = format_places(places[:25])
    except Exception as exc:
        return f"стек недоступен: {exc}"
    if not places:
        return "стек недоступен: поток не найден"
    return "".join(lines).rstrip()


def _windows_place(thread_id: int) -> str:
    """Нашего кода в стеке нет: чем занят поток окна и кого он ждёт, говорит сама Windows."""
    try:
        from platforms.windows.thread_wait import waits_for

        waited = waits_for(thread_id)
    except Exception:
        hidden_error()
        waited = ""
    return f"внутри Windows: {waited}" if waited else "внутри Qt или Windows"


def _gui_place() -> str:
    """Чем занят поток окна, одной короткой фразой в начале сообщения: по ней зависания разных причин в базе отчётов не
    складываются в одно (22.0.1.103: 44 человека одной строкой, и ни слова, на чём стояло окно). Имена через двоеточие:
    слова с точкой база считает адресами и прячет."""
    from main.post_startup_idle_tasks import running_task_name
    from core.background.ui_thread_guard import gui_thread_id

    try:
        ident = gui_thread_id()
        top = thread_places(ident, 1) if ident is not None else []
    except Exception:
        hidden_error()
        return ""
    if not top:
        return ""
    file_name, _line, function = top[0]
    module = file_name.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".py")
    place = _windows_place(ident) if (module, function) == ("entry", "main") else f"{module}:{function}"
    task = running_task_name().replace(".", ":")
    return f" — {place}" + (f", подготовка {task}" if task else "")


# Сколько верхних кадров стека берётся в один замер и сколько мест показывать в итоге.
_SAMPLE_DEPTH = 4
_SAMPLE_PLACES_SHOWN = 6


def _sample_gui_stack() -> str:
    """Короткая метка «где сейчас поток окна»: несколько верхних кадров одной строкой.

    Один стек в начале заморозки показывает случайное место. Чтобы понять, на
    что ушли секунды, наблюдатель снимает такую метку на каждом шаге, пока
    окно стоит, и в конце пишет, какие места встречались чаще всего.
    """
    from core.background.ui_thread_guard import gui_thread_id

    try:
        ident = gui_thread_id()
        places = thread_places(ident, _SAMPLE_DEPTH)
    except Exception:
        hidden_error()
        return ""
    parts: list[str] = []
    for file_name, line, function in places:
        name = file_name.replace("\\", "/").rsplit("/", 2)
        parts.append(f"{'/'.join(name[-2:])}:{line} {function}")
    if places and parts[0].endswith(" main") and "/entry.py:" in parts[0]:
        return _windows_place(ident)  # своего кода нет: место на каждом замере называет Windows
    return " ← ".join(parts)


# Вершины стека потоков, которые просто ждут: очередь, условие, сон, select.
_IDLE_THREAD_FUNCTIONS = frozenset({"wait", "get", "sleep", "select", "_worker", "run_forever", "_run_once"})


# Сколько мест в коде перечислять в сообщении о заморозке.
_BUSY_LINES_LIMIT = 20


def _format_busy_threads() -> str:
    """Чем заняты остальные потоки: по одной строке на поток.

    Когда стек GUI-потока кончается на app.exec(), сам
    он питоновский код не выполняет: либо работает Qt (отрисовка), либо ждёт
    GIL, который держит фоновый поток. Отличить одно от другого можно только
    увидев, что в этот момент исполняют остальные.
    """
    from core.background.ui_thread_guard import gui_thread_id

    skip = {gui_thread_id(), threading.get_ident()}
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    try:
        tops = all_thread_places(1)
    except Exception:
        hidden_error()
        return ""
    # Место в коде → потоки, которые там стоят. Проверки сети держат десятки
    # потоков в одной и той же строке: по строке на поток журнал бы утонул.
    places: dict[str, list[str]] = {}
    for ident, stack in tops.items():
        if ident in skip or not stack:
            continue
        file_name, line, function = stack[0]
        # Потоки, спящие в ожидании задачи, шумят и ничего не объясняют.
        if function in _IDLE_THREAD_FUNCTIONS:
            continue
        places.setdefault(f"{file_name}:{line} {function}", []).append(str(names.get(ident, ident)))
    lines = [
        f"  {owners[0]}: {place}" if len(owners) == 1 else f"  {len(owners)} потоков ({owners[0]}…): {place}"
        for place, owners in sorted(places.items(), key=lambda item: -len(item[1]))
    ]
    if len(lines) > _BUSY_LINES_LIMIT:
        lines = [*lines[:_BUSY_LINES_LIMIT], f"  … и ещё мест: {len(lines) - _BUSY_LINES_LIMIT}"]
    return "\n".join(lines)


class UiFreezeWatchdog(QObject):
    """Измеряет задержку event loop и логирует блокировки интерфейса."""

    # вопрос окну из фонового потока; ответ приходит через обычную очередь сообщений окна, без таймера
    asked = pyqtSignal(float)

    def __init__(
        self,
        *,
        heartbeat_interval_ms: int = HEARTBEAT_INTERVAL_MS,
        freeze_threshold_seconds: float = FREEZE_THRESHOLD_SECONDS,
        repeat_seconds: float = FREEZE_REPEAT_SECONDS,
        thread_dump_min_seconds: float = THREAD_DUMP_MIN_SECONDS,
        hard_freeze_dump_seconds: float = HARD_FREEZE_DUMP_SECONDS,
        jitter_mode: bool = False,
        log_fn=None,
        stack_fn=None,
        busy_threads_fn=None,
        sample_fn=None,
        slept_fn=None,
        window_shown_fn=None,
        dump_dir=None,
        native_timer=None,
        pulse: Pulse | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        # Нижние границы малы ради jitter-режима: рывки интерфейса живут в
        # десятках миллисекунд, и наблюдателю с шагом 500 мс они не видны.
        self._heartbeat_interval_ms = max(5, int(heartbeat_interval_ms))
        self._freeze_threshold = max(0.02, float(freeze_threshold_seconds))
        self._repeat_seconds = max(0.02, float(repeat_seconds))
        self._thread_dump_min_seconds = max(0.0, float(thread_dump_min_seconds))
        self._hard_freeze_dump_seconds = max(0.2, float(hard_freeze_dump_seconds))
        self._jitter_mode = bool(jitter_mode)
        self._log_fn = log_fn
        self._stack_fn = stack_fn or _format_gui_stack
        self._busy_threads_fn = busy_threads_fn or _format_busy_threads
        self._sample_fn = sample_fn or _sample_gui_stack
        self._slept_fn = slept_fn or _slept_seconds
        self._window_shown_fn = window_shown_fn or (lambda: None)
        self._pulse = pulse
        self._slowest: tuple[str, float] = ("", 0.0)  # на чём наблюдатель сам провёл больше всего времени за прошлый шаг
        self._question_open = False
        self._quick_answers = 0
        self.asked.connect(self._answer, Qt.ConnectionType.QueuedConnection)
        self._upload_asked = False
        self._last_tick: float | None = None
        self._last_slept: float | None = None
        # счётчики процессора и длина файла снимков на прошлом шаге: по ним видно, что было за время остановки
        self._last_reading = None
        self._last_dump_size = 0
        self._programs = None  # таблица всех программ: по ней видно, кто занимал компьютер во время остановки
        self._programs_at = 0.0
        self._freeze_reading = None
        # замеры последних секунд: заморозка видна только через две секунды, а считать её нужно с начала
        self._readings: deque = deque(maxlen=READINGS_KEPT)
        self._freeze_place = ""
        self._freeze_hidden = False
        # Замеры «где стоит поток окна» за текущую заморозку: место → сколько раз.
        self._samples: dict[str, int] = {}
        self._dump_dir = dump_dir
        self._native_timer = native_timer
        self._native_timer_owned = native_timer is None
        self._native_timer_failed = False
        self._own_wait: tuple[float, bool] | None = None  # взвод держал программу; ждёт счётчиков, чтобы назвать причину
        self._last_beat = time.monotonic()
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._timer: QTimer | None = None
        self._thread: threading.Thread | None = None
        self._freeze_started_at: float | None = None
        self._last_report_at: float = 0.0
        self.longest_freeze_seconds = 0.0

    # ------------------------------------------------------------------
    # Жизненный цикл
    # ------------------------------------------------------------------

    def start(self) -> None:
        if self._timer is not None:
            return
        timer = QTimer(self)
        timer.setInterval(self._heartbeat_interval_ms)
        timer.timeout.connect(self.beat)
        timer.start()
        self._timer = timer
        self.beat()
        if self._pulse is None:
            self._pulse = Pulse()
        self._pulse.start()

        thread = threading.Thread(
            target=self._watch_loop,
            name="UiFreezeWatchdog",
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._pulse is not None:
            self._pulse.stop()
        timer = self._timer
        self._timer = None
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        # Взведённый faulthandler пережил бы наблюдателя и дампил уже штатно
        # завершающийся процесс.
        native_timer = self._native_timer
        if native_timer is not None and self._native_timer_owned:
            self._native_timer = None
            try:
                native_timer.close()
            except Exception:
                hidden_error()

    # ------------------------------------------------------------------
    # Измерение
    # ------------------------------------------------------------------

    def beat(self) -> None:
        """Отметка живого event loop. Вызывается только в GUI-потоке."""
        with self._lock:
            self._last_beat = time.monotonic()
        self._arm_native_timer()

    def _ask_window(self) -> None:
        """Таймер молчит: спросить окно ещё и обычным сообщением. Новый вопрос — только после ответа на прошлый."""
        if self._question_open:
            return
        self._question_open = True
        try:
            self.asked.emit(time.monotonic())
        except RuntimeError:  # объект окна уже разрушен: программа завершается
            pass

    def _answer(self, asked_at: float) -> None:
        """Ответ окна. Вызывается в GUI-потоке."""
        self._question_open = False
        if time.monotonic() - asked_at <= QUICK_ANSWER_SECONDS:
            self._quick_answers += 1
            self._arm_native_timer()  # окно живо: снимок потоков не нужен

    def _timers_late(self) -> bool:
        return self._quick_answers >= QUICK_ANSWERS_ENOUGH

    def stall_seconds(self, now: float | None = None) -> float:
        with self._lock:
            last_beat = self._last_beat
        return max(0.0, (time.monotonic() if now is None else now) - last_beat)

    def check_once(self, now: float | None = None) -> float:
        """Одна проверка. Возвращает текущую задержку event loop."""
        moment = time.monotonic() if now is None else now
        stall = self.stall_seconds(moment)
        if stall >= self._freeze_threshold / 2 and not self._is_jitter_mode():
            self._ask_window()
        elif self._freeze_started_at is None:
            self._quick_answers = 0

        if stall >= self._freeze_threshold:
            self._take_sample()
            if self._freeze_started_at is None:
                self._freeze_started_at = moment - stall
                self._freeze_reading = self._reading_at(self._freeze_started_at)
                self._freeze_place, self._freeze_hidden = _gui_place(), self._window_shown_fn() is False
                self._last_report_at = moment
                self._upload_asked = False
                self._report_freeze_started(stall)
            elif moment - self._last_report_at >= self._repeat_seconds:
                self._last_report_at = moment
                self._report_freeze_continues(stall)
            if stall >= FREEZE_REPORT_S and not self._upload_asked:
                self._upload_asked = True
                if not self._harmless_reason(stall):
                    self._send_freeze_report(stall)
            return stall

        if self._freeze_started_at is not None:
            duration = max(0.0, moment - self._freeze_started_at)
            self.longest_freeze_seconds = max(self.longest_freeze_seconds, duration)
            self._freeze_started_at = None
            self._report_freeze_ended(duration)
            self._samples, self._quick_answers = {}, 0
        return stall

    def tick(self, now: float | None = None) -> None:
        """Шаг фонового потока: сначала проверка самого себя, потом окна."""
        moment = time.monotonic() if now is None else now
        stuck_at, self._slowest = self._slowest, ("", 0.0)
        try:
            slept = self._slept_fn()
        except Exception:
            hidden_error()
            slept = None
        last_tick, last_slept = self._last_tick, self._last_slept
        self._last_tick, self._last_slept = moment, slept
        gap = 0.0 if last_tick is None else moment - last_tick
        reading, dump_size = self._last_reading, self._last_dump_size
        self._last_reading = self._timed("счётчики процессора и диска", pause_facts.read)
        self._last_dump_size = self._timed("файл снимков", self._dump_written)
        self._readings.append((moment, self._last_reading))
        self._tell_own_wait(moment)
        alone = gap >= SHORT_GAP_SECONDS and self._stood_alone(last_tick, moment)
        if gap < SELF_GAP_SECONDS or alone or self._is_jitter_mode():
            if self._programs is None or moment - self._programs_at >= PROGRAMS_EVERY_SECONDS and self._freeze_started_at is None:
                self._programs, self._programs_at = self._timed("таблица процессов", pause_facts.program_table), moment
            if alone and gap >= SELF_GAP_SECONDS:
                where = f" (больше всего — {stuck_at[0]}, {stuck_at[1]:.1f} с)" if stuck_at[1] >= 1.0 else ""
                self._log(f"Сторож окна сам простоял {gap:.1f} с{where}, программа в это время работала", "INFO")
                pause_facts.note_event("watchdog", "late", gap, place=stuck_at[0])
            elif gap >= SHORT_GAP_SECONDS and not alone and not self._is_jitter_mode():
                self._forgive(gap - self._heartbeat_interval_ms / 1000.0)
                self._note_short_pause(gap, reading)
            self._timed("вопросы о стоящем окне", lambda: self.check_once(moment))
            return
        self._report_pause(
            gap,
            slept - last_slept if slept is not None and last_slept is not None else 0.0,
            reading or self._last_reading,
            dump_size,
        )
        # окну — новый отсчёт: сколько оно стоит само, видно только с этого мига
        self._freeze_started_at = None
        self._samples = {}
        with self._lock:
            self._last_beat = max(self._last_beat, moment)

    def _timed(self, name: str, call):
        started = time.perf_counter()
        try:
            return call()
        finally:
            took = time.perf_counter() - started
            if took > self._slowest[1]:
                self._slowest = (name, took)

    def _stood_alone(self, since: float, until: float) -> bool:
        """Опоздал только наблюдатель: пульс программы всё это время бился."""
        silence = self._pulse.silence(since, until) if self._pulse is not None else None
        return silence is not None and silence < min(SHORT_GAP_SECONDS, (until - since) / 2)

    def _forgive(self, seconds: float) -> None:
        """Вся программа постояла: эти секунды не идут в счёт окну."""
        with self._lock:
            self._last_beat += seconds
        if self._freeze_started_at is not None:
            self._freeze_started_at += seconds

    def _note_short_pause(self, gap: float, before) -> None:
        """До 22.0.1.137 о таких остановках был известен только счёт: 1458 у 285 человек за вечер, и ни причины, ни видно ли
        было окно."""
        cause = pause_facts.outside_cause(gap, before, self._last_reading) or "причина не видна"
        shown = {True: "на экране", False: "скрыто"}.get(self._window_shown_fn(), "неизвестно")
        place = _gui_place().removeprefix(" — ")
        load = pause_facts.load_text(before, self._last_reading) if before is not None and self._last_reading is not None else ""
        self._log(f"Вся программа постояла {gap:.1f} с: {cause}, окно {shown}" + (f", его поток: {place}" if place else "")
                  + (f" ({load})" if load else "") + _engine_words(gap), "INFO")
        pause_facts.note_event("pause", "short", gap, cause=cause, window=shown, place=place)

    def _dump_written(self) -> int:
        try:
            return int(self._native_timer.written()) if self._native_timer is not None else 0
        except Exception:
            hidden_error()
            return 0

    def _dump_since(self, offset: int) -> str:
        """Снимок потоков, который за время остановки записал нативный таймер (он работает без общего замка Python)."""
        try:
            return str(self._native_timer.text_since(offset)) if self._native_timer is not None else ""
        except Exception:
            hidden_error()
            return ""

    def _snapshot_due(self, gap: float) -> bool:
        was_due = getattr(self._native_timer, "was_due", None)
        until = self._last_tick if self._last_tick is not None else time.monotonic()
        return bool(was_due(until - gap, until)) if was_due is not None else True

    def _report_pause(self, gap: float, slept: float, before, dump_offset: int) -> None:
        """Стояла вся программа, а не окно: сон компьютера, приостановка или нехватка процессора и диска."""
        if slept >= gap * 0.5:
            self._log(f"Компьютер спал {self._format_pause(gap)}, программа продолжает работу", "INFO")
            return
        if gap >= SUSPENDED_GAP_SECONDS:
            self._log(f"Windows приостановила программу на {self._format_pause(gap)} (режим ожидания)", "INFO")
            return
        dump = self._dump_since(dump_offset)
        short, why = pause_facts.verdict(gap, before, self._last_reading, dump, pause_facts.disk_waits(), self._busy_programs(),
                                         pause_facts.start_words(gap), self._snapshot_due(gap))
        from core.background.ui_thread_guard import gui_thread_id

        window = gui_thread_id()
        places = pause_facts.thread_lines(dump, {window: "поток окна"} if window is not None else None)
        place = pause_facts.window_place(dump, window)
        tail = "\nГде стояли потоки во время остановки:\n" + "\n".join(places) if places else self._busy_threads_tail()
        outside = short in pause_facts.OUTSIDE_CAUSES
        where = f" — {place}" if place else ""
        self._log(f"Вся программа стояла {gap:.1f}с{where}, вместе с фоновыми потоками: {why}{_engine_words(gap)}.{tail}",
                  "INFO" if outside else "⚠ WARNING")
        held = short == pause_facts.HELD_FROM_OUTSIDE
        antivirus = pause_facts.antivirus_name() if held else ""
        pause_facts.note_event("pause", short, gap, antivirus=antivirus, cause=short, place=place)
        if held:
            pause_facts.tell_held(antivirus, gap)
        # кто придержал программу снаружи, ещё не известно: журналы таких остановок нужны
        if gap >= FREEZE_REPORT_S and (held or not outside):
            self._request_upload(gap, ["вся программа стояла", short])

    def _busy_programs(self) -> str:
        """Кто занимал процессор и диск. До 22.0.1.98 журнал писал «процессор был занят другими программами», а какими —
        оставалось гадать."""
        try:
            before, self._programs = self._programs, pause_facts.program_table()
            return pause_facts.busiest_programs(before, self._programs)
        except Exception:
            hidden_error()
            return ""

    @staticmethod
    def _format_pause(seconds: float) -> str:
        minutes = int(seconds // 60)
        if minutes < 1:
            return f"{seconds:.0f} с"
        return f"{minutes // 60} ч {minutes % 60} мин" if minutes >= 60 else f"{minutes} мин"

    def _take_sample(self) -> None:
        try:
            place = str(self._sample_fn() or "")
        except Exception:
            hidden_error()
            return
        if place:
            self._samples[place] = self._samples.get(place, 0) + 1

    def _samples_tail(self) -> str:
        """Хвост сообщения о конце заморозки: где поток окна стоял чаще всего."""
        total = sum(self._samples.values())
        if total < 2:
            return ""
        top = sorted(self._samples.items(), key=lambda item: -item[1])[:_SAMPLE_PLACES_SHOWN]
        lines = [f"  {count} из {total}: {place}" for place, count in top]
        return "\nГде стоял поток окна (замеры за время блокировки):\n" + "\n".join(lines)

    def _watch_loop(self) -> None:
        interval = self._heartbeat_interval_ms / 1000.0
        while not self._stop_event.wait(interval):
            try:
                self.tick()
            except Exception:
                # Наблюдатель не имеет права уронить приложение.
                hidden_error()

    # ------------------------------------------------------------------
    # Отчёты
    # ------------------------------------------------------------------

    def _log(self, message: str, level: str) -> None:
        log_fn = self._log_fn
        if log_fn is None:
            try:
                from log.log import log as log_fn
            except Exception:
                hidden_error()
                return
        try:
            log_fn(message, level)
        except Exception:
            hidden_error()

    def _is_jitter_mode(self) -> bool:
        """Режим охоты за рывками включается явно, а не угадывается по порогу."""
        return self._jitter_mode

    @staticmethod
    def _format_stall(stall: float) -> str:
        return f"{stall * 1000:.0f}мс" if stall < 1.0 else f"{stall:.1f}с"

    def _report_freeze_started(self, stall: float) -> None:
        headline = (
            f"Рывок интерфейса: кадр задержан на {self._format_stall(stall)}"
            if self._is_jitter_mode()
            else f"Интерфейс не отвечает {stall:.1f}с{_gui_place()}"
        )
        self._log(
            f"{headline}. Стек GUI-потока:\n{self._stack_fn()}"
            f"{self._busy_threads_tail()}"
            f"{self._save_full_dump(stall)}",
            # предупреждение пишется в конце, когда по замерам видно, программа ли виновата
            "⚠ WARNING" if self._is_jitter_mode() else "INFO",
        )

    def _harmless_reason(self, seconds: float) -> str:
        """Почему эта заморозка — не беда программы; пусто — беда. Скрытого окна никто не ждёт, а занятый другими
        программами компьютер программа не исправит: 23 из 29 заморозок 22.0.1.105–107 были такими."""
        if self._timers_late():
            return TIMERS_LATE
        if self._freeze_hidden:
            return "окно было скрыто"
        return pause_facts.outside_cause(seconds, self._freeze_reading, self._last_reading)

    def _reading_at(self, moment: float):
        """Последний замер не позже этого мига; нет такого — самый старый из имеющихся."""
        earlier = [reading for at, reading in self._readings if at <= moment]
        if earlier:
            return earlier[-1]
        return self._readings[0][1] if self._readings else self._last_reading

    def _send_freeze_report(self, stall: float) -> None:
        if self._is_jitter_mode():
            return
        try:
            from reports.collector import frames_of_text

            where = frames_of_text(self._stack_fn())
        except Exception:
            hidden_error()
            where = []
        self._request_upload(stall, where)

    @staticmethod
    def _request_upload(stall: float, where: list[str]) -> None:
        try:
            from reports.public import request_log_upload

            request_log_upload("freeze", {"stall_s": round(stall, 1), "where": where})
        except Exception:
            hidden_error()

    def _busy_threads_tail(self) -> str:
        """Хвост сообщения о рывке: какие фоновые потоки работали в этот момент."""
        # Пишется при любой заморозке, не только в режиме охоты за рывками: полный
        # дамп потоков снимается лишь с пяти секунд, а первое сообщение приходит раньше.
        try:
            busy = str(self._busy_threads_fn() or "")
        except Exception:
            hidden_error()
            return ""
        return f"\nЗанятые фоновые потоки:\n{busy}" if busy else ""

    def _report_freeze_continues(self, stall: float) -> None:
        headline = (
            f"Интерфейс всё ещё стоит ({self._format_stall(stall)})"
            if self._is_jitter_mode()
            else f"Интерфейс всё ещё не отвечает {stall:.1f}с{_gui_place()}"
        )
        self._log(
            f"{headline}. Стек GUI-потока:\n{self._stack_fn()}"
            f"{self._save_full_dump(stall)}",
            "INFO" if not self._is_jitter_mode() and self._harmless_reason(stall) else "⚠ WARNING",
        )

    def _report_freeze_ended(self, duration: float) -> None:
        if self._is_jitter_mode():
            self._log(f"Интерфейс снова отвечает, рывок длился {self._format_stall(duration)}", "INFO")
            return
        reason = self._harmless_reason(duration)
        self._freeze_place = self._settled_place()
        # причина ещё и полем: в базе отчётов русские слова в итоге события не сохраняются, и 523 заморозки 22.0.1.133 из 557
        # остались без причины
        pause_facts.note_event("freeze", reason or "program", duration, place=self._freeze_place.removeprefix(" — "),
                               cause=reason or "сама программа")
        tail = f"{self._freeze_load(duration)}{self._samples_tail()}"
        if reason:
            self._log(f"Интерфейс снова отвечает, блокировка длилась {duration:.1f}с, {reason}{tail}", "INFO")
        else:
            self._log(f"Интерфейс не отвечал {duration:.1f}с{self._freeze_place}, теперь отвечает{tail}", "⚠ WARNING")

    def _settled_place(self) -> str:
        """Где поток окна стоял чаще всего, если это внутри Windows: первый замер случаен, а хвост строки с остальными
        замерами до базы отчётов не доходит (там первые 300 знаков)."""
        if not self._freeze_place.startswith(" — внутри") or not self._samples:
            return self._freeze_place
        place = max(self._samples, key=self._samples.get)
        return f" — {place}" if place.startswith("внутри") else self._freeze_place

    def _freeze_load(self, seconds: float) -> str:
        """Считала программа в это время или ждала: 18 человек с 22.0.1.88 прислали заморозку внутри Windows и Qt, где стек
        кода программы пуст, и причину было не отличить."""
        before, after = self._freeze_reading, self._last_reading
        if before is None or after is None or before is after:
            return ""
        facts = (pause_facts.start_words(seconds), pause_facts.load_text(before, after), self._busy_programs())
        return f" ({', '.join(fact for fact in facts if fact)})"

    # ------------------------------------------------------------------
    # Дампы всех потоков
    # ------------------------------------------------------------------

    def _save_full_dump(self, stall: float) -> str:
        """Стеки всех потоков в файл: интерфейс обычно блокирует чужой поток.

        Возвращает готовый хвост для лог-сообщения, потому что путь к отчёту
        нужен там же, где сообщение о заморозке.
        """
        if stall < self._thread_dump_min_seconds:
            return ""
        try:
            from log.thread_dump import (
                format_thread_dump,
                is_thread_dump_disabled,
                save_thread_dump,
            )
            from core.background.ui_thread_guard import gui_thread_id

            if is_thread_dump_disabled():
                return ""
            report = format_thread_dump(
                stalled_seconds=stall,
                gui_thread_ident=gui_thread_id(),
            )
            path = save_thread_dump(report, folder=self._dump_dir)
        except Exception:
            hidden_error()
            return ""
        return f"\nСтеки всех потоков: {path}" if path else ""

    def _note_loader_pause(self, timer) -> None:
        """Windows долго не давала загружать библиотеки: программа работала, но всё, что ждало новую библиотеку, стояло."""
        take = getattr(timer, "take_loader_pause", None)
        pause = float(take()) if take is not None else 0.0
        if pause >= LOADER_PAUSE_SECONDS:
            self._log(
                f"Загрузка библиотек Windows была занята {pause:.1f} с (обычно их файлы проверяет антивирус)", "INFO")

    def _note_own_wait(self, timer) -> None:
        """Сторож сам держал программу: до 22.0.1.138 это было видно только строкой «thread_dump:arm» в чужой остановке."""
        take = getattr(timer, "take_own_wait", None)
        wait = float(take()) if take is not None else 0.0
        if wait >= OWN_WAIT_SECONDS:
            self._own_wait = (wait, bool(getattr(timer, "previous_hurried", False)))

    def _tell_own_wait(self, moment: float) -> None:
        """Строку пишет наблюдатель, когда снял счётчики после ожидания: 33 человека с 22.0.1.139 ждали таймер в среднем 2 с
        при высоком приоритете, и чего не хватало компьютеру, видно не было."""
        if self._own_wait is None:
            return
        (wait, hurried), self._own_wait = self._own_wait, None
        cause = pause_facts.outside_cause(wait, self._reading_at(moment - wait - 1.0), self._last_reading) or "причина не видна"
        self._log(f"Сторож зависаний сам держал программу {wait:.1f} с: его запасной таймер не просыпался (высокий "
                  f"приоритет {'был' if hurried else 'не дан'}; {cause})", "INFO")
        pause_facts.note_event("watchdog", "rearm", wait, priority="high" if hurried else "normal", cause=cause)

    def _arm_native_timer(self) -> None:
        """Перевзводит сторожевой таймер: живой event loop — значит дампа нет.

        Этот уровень нужен ровно там, где два верхних не работают: при дедлоке
        фоновый поток держит GIL, и питоновский наблюдатель не выполнится.
        """
        if self._native_timer_failed:
            return
        timer = self._native_timer
        if timer is None:
            if not self._native_timer_owned:
                return
            try:
                from log.thread_dump import (
                    FAULTHANDLER_DUMP_NAME,
                    FaulthandlerHangTimer,
                    dump_reports_dir,
                    is_thread_dump_disabled,
                )

                if is_thread_dump_disabled():
                    self._native_timer_failed = True
                    return
                folder = self._dump_dir if self._dump_dir is not None else dump_reports_dir()
                timer = FaulthandlerHangTimer(Path(folder) / FAULTHANDLER_DUMP_NAME)
            except Exception:
                hidden_error()
                self._native_timer_failed = True
                return
            self._native_timer = timer
        try:
            timer.arm(self._hard_freeze_dump_seconds)
            self._note_loader_pause(timer)
            self._note_own_wait(timer)
        except Exception:
            # Без файла или без faulthandler остаются два верхних уровня.
            hidden_error()
            self._native_timer = None
            self._native_timer_failed = True


_WATCHDOG: UiFreezeWatchdog | None = None

# Диагностический режим для рывков: `ZAPRET_UI_JITTER_MS=60` заставляет
# наблюдателя ловить не «программа не отвечает», а короткие задержки кадра,
# из-за которых интерфейс дёргается. Порог задаётся в миллисекундах.
UI_JITTER_ENV = "ZAPRET_UI_JITTER_MS"
UI_JITTER_MIN_MS = 20


def jitter_threshold_ms() -> int:
    """Порог jitter-режима из окружения. 0 — режим выключен."""
    import os

    raw = str(os.environ.get(UI_JITTER_ENV, "") or "").strip()
    if not raw:
        return 0
    try:
        value = int(float(raw))
    except ValueError:
        return 0
    if value < UI_JITTER_MIN_MS:
        return 0
    return value


def build_watchdog_settings(jitter_ms: int) -> dict[str, float | int]:
    """Параметры наблюдателя: штатные или заточенные под ловлю рывков."""
    if jitter_ms <= 0:
        return {}
    threshold_seconds = jitter_ms / 1000.0
    return {
        "jitter_mode": True,
        # Бить чаще порога, иначе рывок укладывается между ударами.
        "heartbeat_interval_ms": max(5, jitter_ms // 3),
        "freeze_threshold_seconds": threshold_seconds,
        "repeat_seconds": max(0.2, threshold_seconds * 4),
        # thread_dump_min_seconds намеренно оставлен штатным: файлы со стеками
        # всех потоков нужны только для настоящих заморозок, иначе каждый рывок
        # писал бы отчёт в папку крэш-логов.
    }


def install_ui_freeze_watchdog(window_shown_fn=None) -> UiFreezeWatchdog:
    """Ставит наблюдателя один раз на процесс. window_shown_fn — на экране ли окно (False — скрыто, None — не известно)."""
    global _WATCHDOG
    if _WATCHDOG is None:
        jitter_ms = jitter_threshold_ms()
        _WATCHDOG = UiFreezeWatchdog(window_shown_fn=window_shown_fn, **build_watchdog_settings(jitter_ms))
        _WATCHDOG.start()
        if jitter_ms:
            try:
                from log.log import log

                log(
                    f"UI jitter watchdog: логируются задержки кадра дольше {jitter_ms}мс "
                    f"({UI_JITTER_ENV})",
                    "INFO",
                )
            except Exception:
                hidden_error()
    return _WATCHDOG


def shutdown_ui_freeze_watchdog() -> None:
    global _WATCHDOG
    watchdog = _WATCHDOG
    _WATCHDOG = None
    if watchdog is not None:
        watchdog.stop()


__all__ = [
    "FREEZE_REPEAT_SECONDS",
    "FREEZE_THRESHOLD_SECONDS",
    "HARD_FREEZE_DUMP_SECONDS",
    "HEARTBEAT_INTERVAL_MS",
    "THREAD_DUMP_MIN_SECONDS",
    "UI_JITTER_ENV",
    "UI_JITTER_MIN_MS",
    "UiFreezeWatchdog",
    "build_watchdog_settings",
    "install_ui_freeze_watchdog",
    "jitter_threshold_ms",
    "shutdown_ui_freeze_watchdog",
]
