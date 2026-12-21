"""Чужой winws рядом с работающим Zapret: предупреждение с кнопкой «Закрыть другую копию».

Два обхода DPI делят один WinDivert и мешают друг другу: сайты то открываются, то нет. Автоотчёты 2026-12-21: за час
так было примерно у 90 человек — рядом работала сборка zapret-discord-youtube (её bin/winws.exe), а программа только
писала об этом в журнал. Теперь она показывает уведомление и по кнопке закрывает те копии.

Закрывается то, что в момент нажатия по свежему снимку процессов — чужой winws (номер из уведомления мог достаться
другой программе, а уведомление — устареть). Свой движок программа не трогает — его в «чужих» не бывает (process_probe).
"""

from __future__ import annotations

from app_notifications import advisory_notification, dismiss_notification, notification_action

ACTION_CLOSE = "close_foreign_winws"
# то же, но Zapret из-за этой копии не запустился: после закрытия запуск повторяется сам
ACTION_CLOSE_AND_START = "close_foreign_winws_start"
# одно место для уведомления: новое (другая копия) заменяет прежнее, а когда чужих не осталось — оно убирается.
# Проверка 22.0.1.53 на win10: без этого плашки копились (по одной на каждый новый набор процессов)
SLOT = "runtime.foreign_winws"


def _folder(path: str) -> str:
    text = str(path or "").replace("/", "\\")
    parts = [p for p in text.split("\\") if p]
    if len(parts) >= 2 and parts[-2].lower() == "bin":
        parts = parts[:-2]  # …\zapret-discord-youtube-1.9.9d\bin\winws.exe → папка сборки
    else:
        parts = parts[:-1]
    return parts[-1] if parts else text


def notification_for(foreign: dict[int, str], *, blocked_start: bool = False) -> dict | None:
    """blocked_start — Zapret из-за этой копии не запустился (драйвер WinDivert занят ею): кнопка закрывает её
    и запускает Zapret снова (автоотчёты 2026-12-21: «Драйвер WinDivert (Monkey) выгружается, но его ещё держит
    другая программа» с чужим winws рядом — была только красная ошибка, без кнопки)."""
    pids = sorted(int(pid) for pid in foreign)
    if not pids:
        return None
    names = ", ".join(sorted({_folder(path) or "winws" for path in foreign.values()}))
    value = ",".join(str(pid) for pid in pids)
    if blocked_start:
        title = "Другой обход мешает запуску"
        content = (
            f"Zapret не запустился: рядом работает ещё один winws ({names}) и держит драйвер WinDivert. "
            "Закройте другую копию — Zapret запустится сам."
        )
        button = notification_action(ACTION_CLOSE_AND_START, "Закрыть другую копию и запустить", value=value)
    else:
        title = "Работает другой обход DPI"
        content = (
            f"Рядом с Zapret запущен ещё один winws ({names}). Два обхода делят один драйвер WinDivert и мешают друг "
            "другу: сайты то открываются, то нет. Закройте другую копию — кнопкой ниже или сами."
        )
        button = notification_action(ACTION_CLOSE, "Закрыть другую копию", value=value)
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


def dismissal() -> dict:
    """Уведомление больше не нужно: чужих winws рядом не осталось."""
    return dismiss_notification(SLOT)


def close(pids, *, scan=None, kill=None) -> tuple[bool, str, list]:
    """Закрыть эти чужие winws. Итог — как у других кнопок уведомлений: (удалось, текст, []).

    scan/kill подменяются в тестах; по умолчанию — свежий снимок процессов и закрытие через WinAPI."""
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
        return True, "Другой копии уже нет.", []
    closed, failed = [], []
    for pid in targets:
        try:
            (closed if kill(pid, wait_timeout_ms=5000) else failed).append(pid)
        except Exception:
            failed.append(pid)
    if failed:
        return False, (
            f"Не удалось закрыть: {', '.join(_folder(foreign[pid]) for pid in failed)}. Закройте её сами "
            "(окно той сборки или «Диспетчер задач» → winws.exe)."
        ), []
    return True, f"Закрыто: {', '.join(_folder(foreign[pid]) for pid in closed)}.", []


__all__ = ["ACTION_CLOSE", "ACTION_CLOSE_AND_START", "SLOT", "close", "dismissal", "notification_for"]
