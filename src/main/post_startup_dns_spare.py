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
ENGINE_WATCH_S = 120.0  # встроенный шифрованный DNS отвечает
ENGINE_SILENT_S = 30.0  # не ответил: спросить снова скоро, человек сидит без сайтов
SLOT = "dns.spare"
ENGINE_SLOT = "dns.engine"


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


def engine_notification(why: str) -> dict:
    return advisory_notification(
        level="warning", title="Шифрованный DNS не работает",
        content=(
            f"Встроенный шифрованный DNS не отвечает{f': {why}' if why else ''}. Без него не открывался ни один сайт, поэтому программа "
            "временно вернула автоматический DNS. Когда шифрованный ответит, она поставит его назад сама."
        ),
        source=ENGINE_SLOT, queue="immediate", duration=-1, slot=ENGINE_SLOT, buttons=[notification_action("dismiss", "Понятно")],
        tray_title="Шифрованный DNS не работает", tray_content="Программа вернула автоматический DNS, чтобы сайты открывались.",
    )


def install_dns_spare_watch(startup_host, *, dns_feature, notify, bypass_running=None) -> None:
    """Свой поток: он почти всё время спит, а в общей очереди «dns» шаг ждал бы минутную проверку чужих серверов."""

    def _tell(event) -> None:
        notify(notification_for(event))

    def _tell_engine(why: str) -> None:
        notify(engine_notification(why))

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
                    dns_feature.engine_upgrade()
                delay = float(dns_feature.spare_step(_tell))
            except Exception as exc:
                log(f"Запасной DNS: шаг наблюдения не выполнен: {exc}", "WARNING")
            until = time.monotonic() + max(1.0, delay)
            while is_startup_host_alive(startup_host):
                pause = ENGINE_WATCH_S
                try:
                    # Обход остановлен — серверы могут закрыться в любую минуту: спрашивать чаще.
                    stopped = bypass_running is not None and not bypass_running()
                    pause = ENGINE_WATCH_S if dns_feature.engine_step(_tell_engine, bypass_running) and not stopped else ENGINE_SILENT_S
                except Exception as exc:
                    log(f"Встроенный шифрованный DNS: шаг наблюдения не выполнен: {exc}", "WARNING")
                left = until - time.monotonic()
                time.sleep(max(1.0, min(pause, left)))
                if left <= pause:
                    break

    bind_startup_gate(
        startup_host.startup_interactive_ready,
        lambda: start_daemon_thread("dns-spare", _watch),
        is_ready=lambda: bool(startup_host.startup_state.interactive_logged),
    )


__all__ = ["engine_notification", "install_dns_spare_watch", "notification_for"]
