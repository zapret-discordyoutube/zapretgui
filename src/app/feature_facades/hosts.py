from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from app.performance_metrics import log_ui_timing_since


@dataclass(frozen=True, slots=True)
class HostsFeature:
    refresh_applied_selection: Callable
    # Умный движок: проверка адресов включённых сервисов (hosts.commands.check_addresses).
    check_addresses: Callable
    # Раз в час: не ожил ли молчащий профиль и есть ли ему замена (hosts.profile_health).
    retry_silent_profiles: Callable
    warm_page_data_cache: Callable
    peek_page_snapshot: Callable
    get_hosts_path_str: Callable
    load_page_snapshot: Callable
    apply_hosts_changes: Callable
    # Проверка адресов только что включённых сервисов — следом за записью, запись её не ждёт.
    recheck_applied: Callable
    open_hosts_file: Callable
    restore_hosts_permissions: Callable
    load_hosts_text: Callable
    save_hosts_text: Callable
    load_geo_sites: Callable
    load_geo_services_for_site_list: Callable
    load_geo_services_for_name: Callable


def build_hosts_feature() -> HostsFeature:
    def _public():
        from hosts import public as hosts_public

        return hosts_public

    def _warm_page_data_cache() -> bool:
        # Разогревает кэши каталога и hosts: первое открытие страницы
        # получит снимок за миллисекунды. Сам снимок не хранится.
        started_at = time.perf_counter()
        _public().load_page_snapshot()
        log_ui_timing_since("warmup", "hosts", "hosts_warmup.snapshot", started_at, important=True)
        return True

    def _peek_page_snapshot():
        from hosts.page_snapshot import peek_page_snapshot

        return peek_page_snapshot()

    return HostsFeature(
        refresh_applied_selection=lambda *args, **kwargs: _public().refresh_applied_selection(*args, **kwargs),
        check_addresses=lambda *args, **kwargs: _public().check_addresses(*args, **kwargs),
        retry_silent_profiles=lambda: _public().retry_silent_profiles(),
        warm_page_data_cache=_warm_page_data_cache,
        # Только память, без чтения файлов: безопасно звать из UI-потока.
        peek_page_snapshot=lambda: _peek_page_snapshot(),
        get_hosts_path_str=lambda *args, **kwargs: _public().get_hosts_path_str(*args, **kwargs),
        load_page_snapshot=lambda: _public().load_page_snapshot(),
        apply_hosts_changes=lambda *args, **kwargs: _public().apply_hosts_changes(*args, **kwargs),
        recheck_applied=lambda names: _public().recheck_applied(names),
        open_hosts_file=lambda: _public().open_hosts_file(),
        restore_hosts_permissions=lambda: _public().restore_hosts_permissions(),
        load_hosts_text=lambda: _public().load_hosts_text(),
        save_hosts_text=lambda text: _public().save_hosts_text(text),
        # Читает каталог hosts с диска: звать только из фонового потока.
        load_geo_sites=lambda: _public().load_geo_sites(),
        # Гео-сервисы, которым посвящён список сайтов. Тоже читает каталог с диска.
        load_geo_services_for_site_list=lambda text: _public().load_geo_services_for_site_list(text),
        # Гео-сервисы, на которые похоже название профиля («gemini»). Тоже читает каталог с диска.
        load_geo_services_for_name=lambda name: _public().load_geo_services_for_name(name),
    )
