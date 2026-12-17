from __future__ import annotations

from orchestra.native_lists import ASKEY_ALL


def _offline_runner():
    # without a running orchestrator the lists are read and written straight in its database
    from orchestra.orchestra_runner import OrchestraRunner

    return OrchestraRunner()


def create_loaded_locked_manager():
    manager = _offline_runner().locked_manager
    manager.load()
    return manager


def create_loaded_blocked_manager():
    manager = _offline_runner().blocked_manager
    manager.load()
    return manager


def is_default_blocked_pass_domain(hostname: str) -> bool:
    from orchestra.native_lists import is_default_blocked_pass_domain as _is_default

    return bool(_is_default(hostname))


def get_whitelist_snapshot(orchestra_runner=None, *, whitelist_service, refresh: bool = False):
    return whitelist_service.get_snapshot(
        orchestra_runner,
        refresh=refresh,
    )


def add_whitelist_domain(orchestra_runner, domain: str, *, whitelist_service) -> bool:
    return bool(whitelist_service.add_domain(orchestra_runner, domain))


def remove_whitelist_domain(orchestra_runner, domain: str, *, whitelist_service) -> bool:
    return bool(whitelist_service.remove_domain(orchestra_runner, domain))


def clear_whitelist_user_domains(orchestra_runner, domains: list[str], *, whitelist_service) -> int:
    return int(whitelist_service.clear_user_domains(orchestra_runner, domains))


def set_setting(key: str, value, *, runner=None) -> None:
    from settings.dpi.public import set_orchestra_setting

    set_orchestra_setting(key, value, runner=runner)
