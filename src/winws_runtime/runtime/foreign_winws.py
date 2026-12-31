"""Другой обход рядом с работающим Zapret: программа выключает его сама и говорит об этом.

Два обхода DPI делят один WinDivert и мешают друг другу: сайты то открываются, то нет. Автоотчёты 2026-12-21: за час
так было примерно у 90 человек — рядом работала сборка zapret-discord-youtube (её bin/winws.exe), а программа только
писала об этом в журнал. С 22.0.1.52 она показывала уведомление с кнопкой, но его закрывали или не видели: за два дня
26.12.2026 вторая копия работала у 8 % людей. Решение владельца 2026-12-26: «zapret-discord-youtube нужно выключать
принудительно, как и другие обходы, они мешают» — теперь копия закрывается сама (``ForcedClose``). Кнопка осталась для
случая, когда закрыть не вышло или копию снова и снова запускает кто-то ещё.

Закрывается то, что в момент нажатия по свежему снимку процессов — чужой winws (номер из уведомления мог достаться
другой программе, а уведомление — устареть). Свой движок программа не трогает — его в «чужих» не бывает (process_probe).

Чаще всего та копия стоит службой и запускается вместе с Windows: автоотчёты 2026-12-26 — 562 человека из 7018 за два дня,
в 86 % случаев она уже работала, когда открылся Zapret, а у половины людей возвращалась после закрытия. Поэтому её
служба заодно убирается из автозапуска (сама служба остаётся, запустить её можно вручную).
"""

from __future__ import annotations

import threading
import time

from app_notifications import advisory_notification, dismiss_notification, notification_action
from utils.hidden_errors import hidden_error

ACTION_CLOSE = "close_foreign_winws"
# то же, но Zapret из-за этой копии не запустился: после закрытия запуск повторяется сам
ACTION_CLOSE_AND_START = "close_foreign_winws_start"
# одно место для уведомления: новое (другая копия) заменяет прежнее, а когда чужих не осталось — оно убирается.
# Проверка 22.0.1.53 на win10: без этого плашки копились (по одной на каждый новый набор процессов)
SLOT = "runtime.foreign_winws"

ALREADY_GONE = "Другой копии уже нет."

# номер процесса -> (служба, запускается ли вместе с Windows). Узнаёт поток слежения за процессами, читает окно
_services: dict[int, tuple[str, bool]] = {}


def learn_services(foreign: dict[int, str]) -> None:
    """Из потока слежения, до того как о чужих копиях узнает окно: список служб Windows отдаёт за десятки миллисекунд."""
    found: dict[int, tuple[str, bool]] = {}
    if foreign:
        try:
            from platforms import current

            found = dict(current().services.of_processes(foreign))
        except Exception as e:
            from log.log import log

            log(f"Не удалось узнать, служба ли чужой winws: {e}", "INFO")
    _services.clear()
    _services.update(found)


def service_facts(pids) -> tuple[bool, bool]:
    """(есть ли среди них служба, запускается ли какая-то вместе с Windows)."""
    known = [_services[int(pid)] for pid in pids if int(pid) in _services]
    return bool(known), any(auto for _name, auto in known)


def how_it_starts(pid: int) -> str:
    """Для журнала: служба ли это и вернётся ли она после перезагрузки."""
    name, auto = _services.get(int(pid), ("", False))
    if not name:
        return "запущен не службой"
    return f"служба «{name}», " + ("запускается вместе с Windows" if auto else "сама не запускается")


# папки внутри сборки, по которым её не узнать: имя берётся из папки выше них
_INNER_FOLDERS = {"bin", "exe", "app", "engines", "zapret"}


# прежние папки самой программы: с её старой установкой рядом «zaprettwo» в уведомлении никто не узнавал
_OLD_INSTALLS = {"zaprettwo", "zaprettwodev"}
OLD_INSTALL = "старая установка Zapret"


def build_kind(paths) -> str:
    """Для отчёта: что это за обход, одним словом из известных. Имени папки здесь нет: в нём может быть имя человека."""
    kinds = set()
    for path in paths:
        name = _folder(path)
        low = str(path or "").lower()
        if name in {OLD_INSTALL, "GoodbyeDPI", "Zapret Stable", "Zapret Dev"}:
            kinds.add(name)
        else:
            known = ("zapret-discord-youtube", "zapretkvn", "netzapret", "stealthsurf")
            kinds.add(next((k for k in known if k in low), "system" if "\\systemprofile\\" in low else "other"))
    return "+".join(sorted(kinds))


def _folder(path: str) -> str:
    """Имя сборки для человека: …\\zapret-discord-youtube-1.9.9d\\bin\\winws.exe → zapret-discord-youtube-1.9.9d."""
    text = str(path or "").replace("/", "\\")
    parts = [p for p in text.split("\\") if p]
    if parts and parts[-1].lower() == "goodbyedpi.exe":
        return "GoodbyeDPI"
    folders = [p for p in parts[:-1] if not p.endswith(":")]
    if folders and folders[-1].lower() in {"bin", "exe"}:
        folders.pop()
    named = list(folders)
    while named and named[-1].lower() in _INNER_FOLDERS:
        named.pop()  # …\zapretkvn 0.9.56\app\zapret\exe\winws2.exe: уведомление 22.0.1.128 называло её «exe»
    if len(named) >= 2 and named[-2].lower() == "zapret" and named[-1].lower() in {"stable", "dev"}:
        return f"Zapret {named[-1].capitalize()}"
    if named and named[-1].lower() in _OLD_INSTALLS:
        return OLD_INSTALL
    return (named or folders or [text])[-1]


def notification_for(foreign: dict[int, str], *, blocked_start: bool = False, returns: bool = False) -> dict | None:
    """returns — Zapret уже закрывал её несколько раз подряд, и её каждый раз запускает другая программа.
    blocked_start — Zapret из-за этой копии не запустился (драйвер WinDivert занят ею): кнопка закрывает её
    и запускает Zapret снова (автоотчёты 2026-12-21: «Драйвер WinDivert (Monkey) выгружается, но его ещё держит
    другая программа» с чужим winws рядом — была только красная ошибка, без кнопки)."""
    pids = sorted(int(pid) for pid in foreign)
    if not pids:
        return None
    names = ", ".join(sorted({_folder(path) or "winws" for path in foreign.values()}))
    comes_back = any(_services.get(pid, ("", False))[1] for pid in pids)
    value = ",".join(str(pid) for pid in pids)
    if blocked_start:
        title = "Другой обход мешает запуску"
        content = (
            f"Zapret не запустился: рядом работает ещё один winws ({names}) и держит драйвер WinDivert. "
            + ("Она сама запускается вместе с Windows. Кнопка закроет её и уберёт из автозапуска, а Zapret запустится сам."
               if comes_back else "Закройте другую копию — Zapret запустится сам.")
        )
        button = notification_action(ACTION_CLOSE_AND_START, "Закрыть другую копию и запустить", value=value)
    else:
        title = "Работает другой обход DPI"
        content = (
            f"Рядом с Zapret запущен ещё один winws ({names}). Два обхода делят один драйвер WinDivert и мешают друг "
            "другу: сайты то открываются, то нет. "
            + ("Она сама запускается вместе с Windows, поэтому просто закрыть её мало: кнопка закроет её и уберёт из автозапуска."
               if comes_back else "Закройте другую копию — кнопкой ниже или сами.")
        )
        button = notification_action(ACTION_CLOSE, "Закрыть и убрать из автозапуска" if comes_back else "Закрыть другую копию", value=value)
    if returns:
        # отчёты 22.0.1.128: так бывает рядом с Zapret Stable и с Zapret KVN — их окно следит за своим движком
        content = (
            f"Zapret уже несколько раз закрывал другой обход ({names}), но его снова запускает его собственная программа. "
            "Два обхода мешают друг другу: сайты то открываются, то нет. Закройте саму ту программу, вместе со значком "
            "возле часов."
        )
    return advisory_notification(
        level="warning",
        title=title,
        content=content,
        source="runtime.foreign_winws",
        queue="immediate",
        duration=-1,
        buttons=[button, notification_action("dismiss", "Оставить")],
        dedupe_key="runtime.foreign_winws." + ",".join(str(pid) for pid in pids),
        slot=SLOT,
    )


def _closed_notification(foreign: dict[int, str], text: str, *, blocked_start: bool) -> dict:
    names = ", ".join(sorted({_folder(path) or "winws" for path in foreign.values()}))
    text = text.removeprefix(f"Закрыто: {names}.").strip()  # имя уже названо
    return advisory_notification(
        level="info",
        title="Другой обход выключен",
        content=f"Рядом с Zapret работал ещё один обход ({names}). Два обхода мешают друг другу, поэтому Zapret выключил его."
        + (f" {text}" if text else "") + (" Zapret сейчас запустится." if blocked_start else ""),
        source="runtime.foreign_winws.closed",
        queue="immediate",
        duration=-1,
        buttons=[notification_action("dismiss", "Понятно")],
        dedupe_key="runtime.foreign_winws.closed",
        slot=SLOT + ".closed",
    )


class ForcedClose:
    """Закрывает чужие обходы без вопроса, в своём потоке. Одну и ту же копию — не больше трёх раз за десять минут: если её
    каждый раз запускает кто-то ещё (вторая программа Zapret, сторож службы), дальше решает человек."""

    TIMES, WITHIN_S = 3, 600.0

    def __init__(self, notify, *, closer=None, run=None) -> None:
        self._notify = notify
        self._close = closer or close
        self._run = run or (lambda work: threading.Thread(target=work, name="ForeignBypassClose", daemon=True).start())
        self._closed: dict[str, list[float]] = {}

    def __call__(self, foreign: dict[int, str], blocked: bool, *, wait: bool = False) -> bool:
        """False — закрывать без вопроса уже нельзя, нужно уведомление с кнопкой."""
        now = time.monotonic()
        paths = {str(path).casefold() for path in foreign.values()}
        for path in paths:
            self._closed[path] = [t for t in self._closed.get(path, ()) if now - t < self.WITHIN_S]
            if len(self._closed[path]) >= self.TIMES:
                from reports.features import foreign_winws as report

                report("returns", autostart=False, service=False, build=build_kind(foreign.values()))
                return False
        for path in paths:
            self._closed[path].append(now)
        if wait:
            self._work(dict(foreign), blocked)
        else:
            self._run(lambda: self._work(dict(foreign), blocked))
        return True

    def before_start(self, *, scan=None) -> None:
        """Из потока запуска, перед движком. Иначе Zapret сначала не запускался: 22.0.1.128 на win10 16 секунд пробовал дважды,
        показывал ошибку и только потом закрывал ту копию. Здесь закрытие дожидаются, предел тот же."""
        if scan is None:
            from winws_runtime.runtime.process_probe import scan_winws_processes as scan
        foreign = dict(scan().foreign_paths)
        if not foreign:
            return
        learn_services(foreign)
        from log.log import log
        from reports.features import foreign_winws as report

        service, autostart = service_facts(foreign)
        report("seen", service=service, autostart=autostart, build=build_kind(foreign.values()))
        listed = "; ".join(f"PID {pid}: {path}, {how_it_starts(pid)}" for pid, path in foreign.items())
        log(f"Перед запуском найден другой обход: {listed}", "INFO")
        if not self(foreign, False, wait=True):
            log("Другой обход закрывали уже три раза за десять минут, больше не трогаем: дальше решает человек", "INFO")

    def _work(self, foreign: dict[int, str], blocked: bool) -> None:
        from log.log import log

        ok, text, _buttons = self._close(list(foreign))
        log(f"Другой обход рядом с Zapret: {text}", "INFO" if ok else "WARNING")
        if text == ALREADY_GONE:
            return
        notify = self._notify()
        if notify is not None:
            notify(_closed_notification(foreign, text, blocked_start=blocked) if ok else notification_for(foreign, blocked_start=blocked))


def dismissal() -> dict:
    """Уведомление больше не нужно: чужих winws рядом не осталось."""
    return dismiss_notification(SLOT)


def close(pids, *, scan=None, kill=None, services=None) -> tuple[bool, str, list]:
    """Закрыть эти чужие winws. Итог — как у других кнопок уведомлений: (удалось, текст, []).

    scan/kill/services подменяются в тестах; по умолчанию — свежий снимок процессов, закрытие и службы через WinAPI."""
    if scan is None:
        from winws_runtime.runtime.process_probe import scan_winws_processes as scan
    if kill is None:
        from winws_runtime.runtime.system_ops import kill_process_by_pid_runtime as kill

    try:
        foreign = dict(scan().foreign_paths)
    except Exception as e:
        return False, f"Не удалось проверить процессы: {e}", []
    # закрывается каждый чужой winws, что работает в момент нажатия, а не только номера из уведомления: уведомление
    # может висеть давно, та копия уже закрыта, а запущена новая (проверка на win10 2026-12-21: старое уведомление
    # ответило «Другой копии уже нет», хотя рядом работала другая). pids остаются для журнала
    del pids
    targets = sorted(foreign)
    if not targets:
        return True, ALREADY_GONE, []
    service, quiet = _stop_autostart(targets, services)
    closed, failed = [], []
    for pid in targets:
        try:
            (closed if kill(pid, wait_timeout_ms=5000) else failed).append(pid)
        except Exception:
            hidden_error()
            failed.append(pid)
    if failed:
        # копия, которую запускают на секунду, успевает закрыться сама: отчёты 22.0.1.130–133 — пять человек из восьми видели
        # «Не удалось закрыть» о процессе, которого уже нет
        try:
            left = set(dict(scan().foreign_paths))
        except Exception:
            hidden_error()
            left = set(failed)
        gone = [pid for pid in failed if pid not in left]
        failed = [pid for pid in failed if pid in left]
        if gone and not failed and not closed:
            return True, ALREADY_GONE, []
    from reports.features import foreign_winws as report

    report("failed" if failed else "closed", autostart=bool(quiet), service=service, build=build_kind(foreign.values()))
    if failed:
        return False, (
            f"Не удалось закрыть: {', '.join(_folder(foreign[pid]) for pid in failed)}. Закройте её сами "
            "(окно той сборки или «Диспетчер задач» → winws.exe)."
        ), []
    text = f"Закрыто: {', '.join(_folder(foreign[pid]) for pid in closed)}."
    if quiet:
        text += f" Вместе с Windows больше не запустится (служба {', '.join(f'«{name}»' for name in quiet)} осталась, запуск — вручную)."
    return True, text, []


def _stop_autostart(pids: list[int], services=None) -> tuple[bool, list[str]]:
    """(есть ли среди них служба, какие службы больше не запускаются вместе с Windows). До закрытия: у закрытого процесса службы уже нет."""
    from log.log import log

    if services is None:
        from platforms import current

        services = current().services
    try:
        found = dict(services.of_processes(pids))
    except Exception as e:
        log(f"Чужой winws: службы Windows не прочитаны: {e}", "INFO")
        return False, []
    quiet: list[str] = []
    for pid in pids:
        name, auto = found.get(pid, ("", False))
        if not auto or name in quiet:
            continue
        try:
            if services.stop_autostart(name):
                quiet.append(name)
                log(f"Чужой winws: служба «{name}» убрана из автозапуска Windows", "INFO")
        except Exception as e:
            log(f"Чужой winws: служба «{name}» осталась в автозапуске Windows: {e}", "WARNING")
    return bool(found), quiet


__all__ = ["ACTION_CLOSE", "ACTION_CLOSE_AND_START", "ForcedClose", "SLOT", "close", "dismissal", "how_it_starts", "learn_services", "notification_for", "service_facts"]
