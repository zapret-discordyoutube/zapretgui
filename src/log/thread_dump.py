"""Снимки стеков всех потоков для разбора зависаний.

`crash_handler` покрывает падения, но не зависания: процесс жив, окно не
отвечает, а в логе — пустой промежуток. Здесь лежат два инструмента, которыми
`ui.ui_freeze_watchdog` превращает такой эпизод в улику.

Почему уровня два:

* `format_thread_dump()` — питоновский снимок: имена потоков и Python-стеки.
  Читаемый, но выполняется только пока GIL свободен, то есть когда GUI-поток
  занят долгой работой, а не мёртв.
* `FaulthandlerHangTimer` — сторожевой таймер в нативном потоке. Он не берёт
  GIL, поэтому пишет стеки и при настоящем дедлоке: правка QWidget из чужого
  потока на Windows уходит в `SendMessage` оконному потоку, который не может
  ответить, пока вызывающий держит GIL, — в таком эпизоде питоновский код в
  процессе больше не исполняется вообще.

Модуль намеренно не знает про Qt: Qt-обвязка живёт в `ui/ui_freeze_watchdog.py`.
"""

from __future__ import annotations

import _thread
import datetime
import os
import sys
import threading
import time
from pathlib import Path

from log.live_stack import all_thread_places, format_places, places_from

DISABLE_ENV_VAR = "ZAPRET_DISABLE_HANG_DUMPS"
FAULTHANDLER_DUMP_NAME = "hangs_faulthandler.log"
DISARM_WAIT_S = 1.0
DUMP_QUIET_S = 0.9  # столько файл снимка не растёт — снимок дописан
DUMP_GIVE_UP_S = 30.0  # срок вышел, а в файле ничего: снимка уже не будет (диск полон)
DUMP_SOON_S = 0.2  # до срока осталось меньше — считаем, что снимок уже начат
REARM_EVERY_S = 30.0  # чаще взвода нет: каждый может остановить всю программу


def is_thread_dump_disabled(environ: dict[str, str] | None = None) -> bool:
    source = os.environ if environ is None else environ
    return str(source.get(DISABLE_ENV_VAR, "")).strip() == "1"


def format_thread_dump(
    *,
    stalled_seconds: float,
    gui_thread_ident: int | None = None,
    frames: dict[int, object] | None = None,
    threads: list[threading.Thread] | None = None,
    now_text: str | None = None,
) -> str:
    """Читаемый отчёт: имена потоков + Python-стеки на момент вызова."""
    timestamp = now_text or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    stacks = all_thread_places() if frames is None else {ident: places_from(frame) for ident, frame in frames.items()}
    thread_list = list(threading.enumerate()) if threads is None else list(threads)
    names = {int(thread.ident): thread for thread in thread_list if thread.ident is not None}

    lines = [
        "=" * 80,
        f"🧊 UI FREEZE REPORT - {timestamp}",
        "=" * 80,
        "",
        f"Интерфейс не отвечает: {stalled_seconds:.1f}с",
        f"GUI thread id: {gui_thread_ident if gui_thread_ident is not None else 'неизвестен'}",
        f"Всего потоков: {len(thread_list)}",
        "",
    ]

    for ident, places in sorted(stacks.items(), key=lambda item: item[0]):
        thread = names.get(int(ident))
        name = thread.name if thread is not None else "<unknown>"
        marks = []
        if thread is not None and thread.daemon:
            marks.append("daemon")
        if gui_thread_ident is not None and int(ident) == int(gui_thread_ident):
            marks.append("GUI")
        suffix = f" [{', '.join(marks)}]" if marks else ""
        lines.append("─" * 40)
        lines.append(f"Thread {ident}: {name}{suffix}")
        lines.append("─" * 40)
        lines.extend(line.rstrip() for line in format_places(places))
        lines.append("")

    lines.append("=" * 80)
    return "\n".join(lines)


def dump_reports_dir() -> Path:
    from config.runtime_layout import APPLICATION_PATHS

    return Path(APPLICATION_PATHS.crash_logs_dir)


def save_thread_dump(
    report: str,
    *,
    folder: Path | str | None = None,
    now_text: str | None = None,
) -> str:
    """Кладёт отчёт рядом с крэш-логами. Возвращает путь либо пустую строку."""
    try:
        target = Path(folder) if folder is not None else dump_reports_dir()
        target.mkdir(parents=True, exist_ok=True)
        timestamp = now_text or datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        path = target / f"freeze_{timestamp}.log"
        path.write_text(report, encoding="utf-8")
        return str(path)
    except Exception:
        return ""


def _before_new_timer():
    """Потоки программы до взвода; None — не Windows или Windows не сказала (тогда всё как раньше, с обычным приоритетом)."""
    if sys.platform != "win32":
        return None
    try:
        from platforms.windows.thread_priority import own_threads

        return own_threads()
    except Exception:
        return None


def _hurry_new_timer(before) -> bool:
    if before is None:
        return False
    try:
        from platforms.windows.thread_priority import hurry_new_thread

        return hurry_new_thread(before)
    except Exception:
        return False


class FaulthandlerHangTimer:
    """Сторожевой таймер без GIL: единственный уровень, переживающий дедлок.

    `arm()` на каждом ударе окна отодвигает срок, поэтому пока GUI-поток жив и бьётся,
    дампов не будет. Окно молчит, когда срок вышел, — файл со стеками всех потоков.

    Каждый взвод запускает новый поток-таймер, а перевзвод ждёт конца прежнего, не отпуская общий замок Python. Прежний
    поток не начнёт работать, пока Windows загружает какую-нибудь библиотеку (её файл проверяет антивирус), и сторож
    сам останавливал программу: поток окна стоял здесь в 28 снимках из 89 (отчёты 22.0.1.90–93). Спросить, свободен ли
    замок загрузчика, мало: пока файл ещё только открывается, замок свободен, а новые потоки уже ждут (замер на win10
    2026-12-24: 2,41 с с такой проверкой, 0,03 с — с нынешней). Поэтому следом за таймером запускается поток-метка:
    пока она не отметилась, прежний таймер, возможно, не начал работать, и удар пропускается — он остаётся взведённым.

    Два других таких ожидания нашлись 28.12.2026 (отчёты 22.0.1.138: поток окна стоял здесь в 37 долгих остановках).
    Процессор забит чужими программами — прежний поток просыпается через секунды (platforms/windows/thread_priority.py даёт
    ему высокий приоритет). Срок вышел — поток пишет снимок на занятый диск, и до конца записи взвода нет.

    Высокого приоритета мало: в отчётах 22.0.1.139 взвод держал программу в среднем 2 с у 33 человек из 3042. Ждать без
    замка Python faulthandler не умеет, поэтому взводов стало в 15 раз меньше: раз в ``rest_seconds``, а не каждые 2 с.
    Снимок застаёт теперь не каждую долгую остановку (``was_due`` говорит, могла ли эта попасть под срок).
    Файл снимка из потока окна не спрашивается: пока снимок пишется, ответ о размере ждёт того же диска (окно стояло в
    ``written`` у 10 человек); за концом записи следит отдельный поток.
    """

    def __init__(self, path: Path | str, *, rest_seconds: float = REARM_EVERY_S,
                 start_thread_fn=_thread.start_new_thread) -> None:
        self._path = Path(path)
        self._rest_seconds = max(0.0, float(rest_seconds))
        self._file = None
        # где в файле кончается шапка этого запуска: всё, что выше, писали прошлые запуски
        self._session_from = 0
        self._armed = False
        self._start_thread_fn = start_thread_fn
        self._armed_at = 0.0
        self._due_at = 0.0
        self._passed_due_at = 0.0  # последний срок, до которого окно не дожило
        self._size_known = 0  # длина файла без снимка, который сейчас пишется
        self._dump_over: threading.Event | None = None  # срок вышел, поток ждёт конца записи снимка
        self._longest_wait = 0.0
        self.hurried = False  # получил ли нынешний поток-таймер высокий приоритет
        self.previous_hurried = False  # получил ли его тот, которого ждал последний взвод
        self._thread_started = threading.Event()
        self._loader_busy_since: float | None = None
        self._loader_pause = 0.0

    @property
    def path(self) -> Path:
        return self._path

    def _ensure_file(self):
        if self._file is not None:
            return self._file
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self._path, "a", encoding="utf-8")
        handle.write(f"\n{'=' * 60}\n")
        handle.write(f"Session started: {datetime.datetime.now()}\n")
        handle.write(f"{'=' * 60}\n\n")
        handle.flush()
        self._file, self._session_from = handle, os.fstat(handle.fileno()).st_size
        self._size_known = self._session_from
        return handle

    def take_loader_pause(self) -> float:
        """Сколько секунд Windows не давала начать новый поток (загружала библиотеку); отдаётся один раз."""
        pause, self._loader_pause = self._loader_pause, 0.0
        return pause

    def take_own_wait(self) -> float:
        """Сколько секунд самый долгий взвод держал общий замок Python, то есть всю программу; отдаётся один раз."""
        wait, self._longest_wait = self._longest_wait, 0.0
        return wait

    def _dump_in_progress(self, now: float) -> bool:
        """Срок вышел, и поток-таймер пишет снимок (или вот-вот начнёт): отменять его — значит ждать его диск."""
        if now < self._due_at - DUMP_SOON_S:
            return False
        if self._dump_over is None:
            self._dump_over, self._passed_due_at = threading.Event(), self._due_at
            try:
                self._start_thread_fn(self._wait_dump_end, (self._dump_over, self._due_at))
            except RuntimeError:  # программа завершается, новых потоков не будет
                self._dump_over.set()
        return not self._dump_over.is_set()

    def _wait_dump_end(self, over: threading.Event, due_at: float) -> None:
        """Отдельный поток: снимок дописан, когда файл вырос и больше не растёт."""
        seen_size, seen_at = self._size_known, time.monotonic()
        while True:
            size, now = self.written(), time.monotonic()
            if size != seen_size:
                seen_size, seen_at = size, now
            elif now - seen_at >= DUMP_QUIET_S if size != self._size_known else now - due_at >= DUMP_GIVE_UP_S:
                break
            time.sleep(0.05)
        self._size_known = seen_size
        over.set()

    def was_due(self, since: float, until: float) -> bool:
        """Выходил ли срок таймера за это время: только тогда отсутствие снимка что-то значит."""
        return any(since <= due <= until - DUMP_QUIET_S for due in (self._passed_due_at, self._due_at))

    def arm(self, timeout_seconds: float) -> None:
        import faulthandler

        now, timeout = time.monotonic(), max(float(timeout_seconds), 0.1)
        if self._armed and now - self._armed_at < self._rest_seconds:
            return
        if self._armed and not self._thread_started.is_set():
            # Окно живо, а новый поток начаться не может: его не пускает Windows, а не остановка самой программы.
            if self._loader_busy_since is None:
                self._loader_busy_since = now
            return
        if self._armed and self._dump_in_progress(now):
            return
        if self._loader_busy_since is not None:
            self._loader_pause, self._loader_busy_since = now - self._loader_busy_since, None
        file, before = self._ensure_file(), _before_new_timer()
        asked_at = time.monotonic()
        # Таймер переживает весь отдых и ещё ``timeout``: столько окно должно молчать самое меньшее.
        faulthandler.dump_traceback_later(self._rest_seconds + timeout, repeat=False, file=file, exit=False)
        armed_at = time.monotonic()
        self.previous_hurried, self.hurried = self.hurried, _hurry_new_timer(before)
        self._longest_wait = max(self._longest_wait, armed_at - asked_at)
        self._armed, self._armed_at, self._thread_started = True, now, threading.Event()
        self._due_at, self._dump_over = armed_at + self._rest_seconds + timeout, None
        try:
            self._start_thread_fn(self._thread_started.set, ())
        except RuntimeError:  # программа завершается, новых потоков не будет
            self._thread_started.set()

    def written(self) -> int:
        """Сколько байт уже в файле. Спрашивается у открытого файла: размер в папке Windows обновляет только при закрытии."""
        try:
            return os.fstat(self._file.fileno()).st_size if self._file is not None else 0
        except (OSError, ValueError):
            return 0

    def text_since(self, offset: int) -> str:
        """Снимки, записанные после отметки ``written()``, и только этим запуском.

        Пока файл не открыт, отметка — ноль. До 22.0.1.108 первая же остановка после запуска читала файл с начала, принимала
        шапку «Session started» за снимок и писала «один поток чего-то ждал»."""
        if self._file is None:
            return ""
        try:
            with open(self._path, "rb") as handle:
                handle.seek(max(0, int(offset), self._session_from))
                return handle.read(256 * 1024).decode("utf-8", "replace")
        except OSError:
            return ""

    def disarm(self) -> None:
        import faulthandler

        if not self._armed:
            return
        # Отмена тоже ждёт поток-таймер с замком Python: если он так и не начал работать, отменять нечего.
        until = time.monotonic() + DISARM_WAIT_S
        while self._dump_in_progress(time.monotonic()) and time.monotonic() < until:
            time.sleep(0.05)
        if self._thread_started.wait(DISARM_WAIT_S) and not self._dump_in_progress(time.monotonic()):
            faulthandler.cancel_dump_traceback_later()
            self._armed = False

    def close(self) -> None:
        self.disarm()
        if self._armed:  # поток-таймер ещё может начать работать и писать в этот файл
            return
        handle = self._file
        self._file = None
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass


__all__ = [
    "DISABLE_ENV_VAR",
    "FAULTHANDLER_DUMP_NAME",
    "FaulthandlerHangTimer",
    "dump_reports_dir",
    "format_thread_dump",
    "is_thread_dump_disabled",
    "save_thread_dump",
]
