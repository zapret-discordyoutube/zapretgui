"""Запасной DNS, пока Zapret DNS молчит: шаги наблюдения (dns.spare) всё время, пока программа открыта, и уведомления."""

from __future__ import annotations

import time

from app_notifications import advisory_notification, notification_action
from log.log import log
from main.post_startup_gate import bind_startup_gate, is_startup_host_alive
from main.post_startup_threading import start_daemon_thread

# После замены старых адресов на адаптерах (post_startup_dns_migration), но раньше долгих проверок DNS: у кого сервер
# лежит, у того до первого шага не открывается ни один сайт.
FIRST_STEP_DELAY_S = 5.0
RETRY_AFTER_ERROR_S = 600.0
SLOT = "dns.spare"


def notification_for(event) -> dict:
    server = "автоматический DNS провайдера" if event.server == "auto" else event.server
    if event.kind == "back":
        return advisory_notification(
            level="success", title="Zapret DNS снова работает", content=f"Программа вернула его вместо запасного ({server}).",
            source=SLOT, queue="immediate", duration=10000, slot=SLOT,
            tray_title="Zapret DNS снова работает", tray_content="Программа вернула его на место.",
        )
    return advisory_notification(
        level="warning", title="Zapret DNS не отвечает",
        content=(
            f"Без него компьютер не мог узнать адреса сайтов, поэтому программа временно поставила {server}. "
            "Когда Zapret DNS ответит, она вернёт его сама. ChatGPT, Claude, Gemini и Spotify до этого могут не открываться."
        ),
        source=SLOT, queue="immediate", duration=-1, slot=SLOT, buttons=[notification_action("dismiss", "Понятно")],
        tray_title="Zapret DNS не отвечает", tray_content=f"Временно стоит {server}. Программа вернёт Zapret DNS сама.",
    )


def install_dns_spare_watch(startup_host, *, dns_feature, notify) -> None:
    """Свой поток: он почти всё время спит, а в общей очереди «dns» шаг ждал бы минутную проверку чужих серверов."""

    def _tell(event) -> None:
        notify(notification_for(event))

    def _watch() -> None:
        from reports import features

        time.sleep(FIRST_STEP_DELAY_S)
        told_in_use = False
        while is_startup_host_alive(startup_host):
            delay = RETRY_AFTER_ERROR_S
            try:
                if not told_in_use:
                    told_in_use = True
                    features.dns_in_use(dns_feature.servers_in_use())
                delay = float(dns_feature.spare_step(_tell))
            except Exception as exc:
                log(f"Запасной DNS: шаг наблюдения не выполнен: {exc}", "WARNING")
            time.sleep(max(1.0, delay))

    bind_startup_gate(
        startup_host.startup_interactive_ready,
        lambda: start_daemon_thread("dns-spare", _watch),
        is_ready=lambda: bool(startup_host.startup_state.interactive_logged),
    )


__all__ = ["install_dns_spare_watch", "notification_for"]
