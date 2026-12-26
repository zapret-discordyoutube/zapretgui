"""Уведомление «дело в провайдере, а не в Zapret» и «связь вернулась» (orchestra.provider_watch решает, когда)."""

from __future__ import annotations

import time
from collections.abc import Callable

from app_notifications import advisory_notification, dismiss_notification, notification_action
from main.post_startup_gate import is_startup_host_alive

SLOT = "orchestra.provider"
AGAIN_S = 3600.0  # связь то есть, то нет: не чаще раза в час


def notification_for(event: dict, *, vpn: bool = False) -> dict:
    if event.get("ev") == "provider_up":
        if event.get("forgotten"):
            return dismiss_notification(SLOT)
        minutes = max(1, round(int(event.get("sec") or 0) / 60))
        return advisory_notification(
            level="success", title="Связь восстановилась",
            content=f"Сайты без обхода снова открываются. Проблема у провайдера длилась около {minutes} мин.",
            source=SLOT, slot=SLOT, queue="immediate", duration=10000,
            tray_title="Связь восстановилась", tray_content="Сайты снова открываются.",
        )
    who = "провайдера или VPN" if vpn else "провайдера"
    sites = ", ".join(event.get("sites") or ())
    named = f": {sites}" if sites else ""
    return advisory_notification(
        level="warning", title=f"Похоже, проблема у {who}",
        content=(
            f"Не открываются даже сайты, которым обход не нужен{named}. Zapret тут ни при чём, менять настройки не нужно. "
            f"{'Отключите VPN на минуту. Если не помогло, п' if vpn else 'П'}ерезагрузите роутер, а потом позвоните провайдеру. "
            "Когда связь вернётся, программа скажет."
        ),
        source=SLOT, slot=SLOT, queue="immediate", duration=-1, buttons=[notification_action("dismiss", "Понятно")],
        tray_title=f"Похоже, проблема у {who}", tray_content="Не открываются даже сайты, которым обход не нужен. Zapret тут ни при чём.",
    )


def install_provider_notice(startup_host, *, notify: Callable[[dict], None], clock: Callable[[], float] = time.monotonic) -> None:
    from orchestra import provider_watch

    said = {"at": -AGAIN_S, "shown": False}

    def _changed(event: dict, vpn: bool) -> None:  # зовётся из потока событий движка: уведомления безопасны из любого
        if not is_startup_host_alive(startup_host):
            return
        if event.get("ev") == "provider_down":
            if clock() - said["at"] < AGAIN_S:
                return
            said.update(at=clock(), shown=True)
        elif not said["shown"]:
            return
        else:
            said["shown"] = False
        notify(notification_for(event, vpn=vpn))

    provider_watch.on_change(_changed)


__all__ = ["install_provider_notice", "notification_for"]
