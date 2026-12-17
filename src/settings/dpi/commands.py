from __future__ import annotations

from dataclasses import dataclass

from log.log import log
from settings.mode import is_orchestra_launch_method, is_preset_launch_method, normalize_launch_method



@dataclass(slots=True)
class DpiVisibilityState:
    show_orchestra_settings: bool


@dataclass(slots=True)
class DpiInitialState:
    launch_method: str
    visibility: DpiVisibilityState

def load_initial_state() -> DpiInitialState:
    launch_method = get_launch_method()
    return DpiInitialState(
        launch_method=launch_method,
        visibility=describe_visibility(launch_method),
    )

def get_launch_method() -> str:
    from settings.dpi.strategy_settings import get_strategy_launch_method

    return normalize_launch_method(get_strategy_launch_method())


def describe_visibility(method: str) -> DpiVisibilityState:
    method = normalize_launch_method(method, default="")
    return DpiVisibilityState(
        show_orchestra_settings=bool(is_orchestra_launch_method(method)),
    )

def apply_launch_method(method: str) -> str:
    from settings.dpi.strategy_settings import get_strategy_launch_method, set_strategy_launch_method

    previous_method = normalize_launch_method(get_strategy_launch_method())
    next_method = normalize_launch_method(method)

    set_strategy_launch_method(next_method)

    if is_preset_launch_method(previous_method) or is_preset_launch_method(next_method):
        if previous_method != next_method:
            log(f"Смена метода {previous_method} -> {next_method}", "INFO")

    return next_method
