from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True, slots=True)
class DpiSettingsFeature:
    load_initial_state: Callable
    apply_launch_method: Callable
    get_launch_method: Callable
    describe_visibility: Callable
    create_dpi_settings_worker: Callable


def build_dpi_settings_feature() -> DpiSettingsFeature:
    def _public():
        from settings.dpi import public as dpi_public

        return dpi_public

    return DpiSettingsFeature(
        load_initial_state=lambda *args, **kwargs: _public().load_initial_state(*args, **kwargs),
        apply_launch_method=lambda *args, **kwargs: _public().apply_launch_method(*args, **kwargs),
        get_launch_method=lambda *args, **kwargs: _public().get_launch_method(*args, **kwargs),
        describe_visibility=lambda *args, **kwargs: _public().describe_visibility(*args, **kwargs),
        create_dpi_settings_worker=lambda *args, **kwargs: _create_dpi_settings_worker(
            *args,
            load_initial_state=lambda *a, **kw: _public().load_initial_state(*a, **kw),
            apply_launch_method=lambda *a, **kw: _public().apply_launch_method(*a, **kw),
            describe_visibility=lambda *a, **kw: _public().describe_visibility(*a, **kw),
            **kwargs,
        ),
    )


def _create_dpi_settings_worker(
    request_id: int,
    *,
    action: str,
    load_initial_state,
    apply_launch_method,
    describe_visibility,
    method: str = "",
    parent=None,
):
    from settings.dpi.workers import DpiSettingsWorker

    return DpiSettingsWorker(
        request_id,
        action=action,
        load_initial_state=load_initial_state,
        apply_launch_method=apply_launch_method,
        describe_visibility=describe_visibility,
        method=method,
        parent=parent,
    )
