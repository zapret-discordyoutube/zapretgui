from __future__ import annotations

import time

from app_notifications import advisory_notification
from log.log import log
from utils.hidden_errors import hidden_error


def collect_startup_checks_payload(*, verbose_logging_enabled: bool) -> dict:
    started_at = time.perf_counter()
    notifications: list[dict] = []

    from platforms import Cap, current as current_platform

    if not current_platform().has(Cap.WINDOWS_STARTUP_CHECKS):
        # Every check below is about Windows (its services and settings database,
        # GoodbyeDPI, Kaspersky). Linux gets its own startup checks later.
        return {"notifications": [], "duration_ms": 0}
    from startup.check_start import collect_startup_notifications, check_goodbyedpi, check_mitmproxy

    if current_platform().has(Cap.BFE):
        from startup.bfe_util import preload_service_status, ensure_bfe_running

        preload_service_status("BFE")

        bfe_ok, bfe_notification = ensure_bfe_running()
        if bfe_notification is not None:
            notifications.append(bfe_notification)
        if not bfe_ok:
            log("BFE не запущен, продолжаем работу после предупреждения", "⚠ WARNING")

    startup_notifications = collect_startup_notifications()
    notifications.extend(startup_notifications or [])
    log(
        "Startup notifications collected: "
        f"count={len(startup_notifications or [])}",
        "⏱ STARTUP",
    )

    has_gdpi, gdpi_msg = check_goodbyedpi()
    if has_gdpi and gdpi_msg:
        notifications.append(
            advisory_notification(
                level="warning",
                title="Проверка при запуске",
                content=gdpi_msg,
                source="startup.goodbyedpi",
                queue="startup",
                duration=15000,
                dedupe_key="startup.goodbyedpi",
            )
        )

    has_mitmproxy, mitmproxy_msg = check_mitmproxy()
    if has_mitmproxy and mitmproxy_msg:
        notifications.append(
            advisory_notification(
                level="warning",
                title="Проверка при запуске",
                content=mitmproxy_msg,
                source="startup.mitmproxy",
                queue="startup",
                duration=15000,
                dedupe_key="startup.mitmproxy",
            )
        )

    try:
        from startup.kaspersky import _check_kaspersky_antivirus, build_kaspersky_notification

        kaspersky_detected = bool(_check_kaspersky_antivirus())
        log(
            f"Kaspersky startup check: detected={'yes' if kaspersky_detected else 'no'}",
            "⏱ STARTUP",
        )
        if kaspersky_detected:
            kaspersky_notification = build_kaspersky_notification()
            if kaspersky_notification is not None:
                log("Обнаружен антивирус Kaspersky", "⚠️ KASPERSKY")
                notifications.append(kaspersky_notification)
    except Exception:
        hidden_error()

    try:
        # чужие строки «0.0.0.0 сайт» в hosts закрывают заблокированные сайты раньше любого обхода (2026-12-19)
        from hosts.foreign_blocks import startup_notification

        hosts_notification = startup_notification()
        if hosts_notification is not None:
            notifications.append(hosts_notification)
    except Exception as exc:
        log(f"Проверка чужих строк hosts не удалась: {exc}", "DEBUG")

    if verbose_logging_enabled:
        from startup.admin_check_debug import debug_admin_status

        debug_admin_status()

    return {
        "notifications": notifications,
        "duration_ms": int((time.perf_counter() - started_at) * 1000),
    }
