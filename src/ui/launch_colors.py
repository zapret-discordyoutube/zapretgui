"""Цвета состояния запуска: только вид, сами фазы — winws_runtime.launch_control."""

from __future__ import annotations

from winws_runtime.launch_control import BUSY_LAUNCH_PHASES, normalize_launch_phase

# Цвет точки состояния — одинаковый в карточке, в заголовке окна и в трее.
PHASE_COLOR_RUNNING = "#6ccb5f"
PHASE_COLOR_BUSY = "#f5a623"
PHASE_COLOR_FAILED = "#ff6b6b"


def phase_color(phase: str) -> str | None:
    """Цвет точки для фазы; None — остановлен (точки нет или она серая)."""
    normalized = normalize_launch_phase(phase)
    if normalized == "running":
        return PHASE_COLOR_RUNNING
    if normalized in BUSY_LAUNCH_PHASES:
        return PHASE_COLOR_BUSY
    if normalized == "failed":
        return PHASE_COLOR_FAILED
    return None


__all__ = ["PHASE_COLOR_BUSY", "PHASE_COLOR_FAILED", "PHASE_COLOR_RUNNING", "phase_color"]
