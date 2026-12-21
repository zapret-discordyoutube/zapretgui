from __future__ import annotations

from main.post_startup_gate import bind_startup_gate, is_startup_host_alive
from main.post_startup_threading import enqueue_subsystem_task


def install_reports(startup_host) -> None:
    """Автоотчёты (reports) включаются, когда окно готово: свой фоновый поток, запуску не мешают."""

    def _start() -> None:
        if not is_startup_host_alive(startup_host):
            return
        from reports.public import start

        start()

    ready = getattr(startup_host, "startup_interactive_ready", None)
    if ready is None:  # хозяин запуска без сигнала «окно готово» (заглушки тестов): ждать нечего
        return
    bind_startup_gate(
        ready,
        lambda: enqueue_subsystem_task("reports", "ReportsStart", _start),
        is_ready=lambda: bool(startup_host.startup_state.interactive_logged),
    )


__all__ = ["install_reports"]
