from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True, slots=True)
class DnsFeature:
    migrate_outdated_dns_addresses: Callable
    repair_local_dns_proxy: Callable
    warm_page_data_cache: Callable
    consume_warmed_page_data: Callable
    load_page_state: Callable
    # Применение плитки, «Автоматически» или переключателя DoH целиком (dns.apply_choice.DnsApply).
    apply_choice: Callable
    set_doh_enabled: Callable
    flush_dns_cache: Callable
    measure_dns_latency: Callable
    check_dns_answering: Callable
    is_isp_dns_warning_shown: Callable
    mark_isp_dns_warning_shown: Callable
    save_custom_server: Callable
    delete_custom_server: Callable
    duplicate_custom_server: Callable
    run_dns_poisoning_check: Callable
    save_dns_check_results: Callable
    run_domain_lookup: Callable
    run_server_check: Callable
    # Свой сервер Zapret DNS (dns.zapret_dns_server): адрес при запуске, вопрос по имени, отметка.
    adopt_zapret_dns_server: Callable = lambda: ()
    refresh_zapret_dns_server: Callable = lambda: None
    # Запасной DNS, пока Zapret DNS молчит (dns.spare): один шаг наблюдения → через сколько секунд следующий.
    spare_step: Callable = lambda _tell=None: 0.0
    # Работает ли встроенный шифрованный DNS, если им пользуются (dns.engine_watch); False — спросить снова скоро.
    engine_step: Callable = lambda _tell=None, _bypass=None: True
    # Windows 11: сервер, стоящий через шифрование Windows, один раз переводится на движок (dns.engine_upgrade).
    engine_upgrade: Callable = lambda: ""
    set_spare_enabled: Callable = lambda _value: False
    # Какой DNS стоит на адаптерах с интернетом: для автоотчёта.
    servers_in_use: Callable = lambda: ()
    # Адреса чужих серверов, узнанные по имени DoH (dns.provider_addresses): при запуске и раз в сутки.
    adopt_provider_addresses: Callable = lambda: {}
    refresh_provider_addresses: Callable = lambda: []
    # Дошла ли такая проверка до конца: плановая задача тогда записывает «сделано» (utils.probe_gate).
    provider_run_completed: Callable = lambda _changes: False
    # Текст прошлой проверки домена по пути из записи истории; пусто — файла нет.
    load_past_domain_lookup: Callable = lambda _log_file: ""
    load_past_domain_lookup_report: Callable = lambda _log_file: None
    load_past_dns_check_report: Callable = lambda _log_file: None
    load_past_dns_check_text: Callable = lambda _log_file: ""
    load_past_server_check_report: Callable = lambda _log_file: None
    # Свой сервер по его id; None — такого больше нет (удалён).
    find_custom_server: Callable = lambda _server_id: None


def build_dns_feature() -> DnsFeature:
    def _commands():
        from dns import commands as dns_commands

        return dns_commands

    def _public():
        from dns import public as dns_public

        return dns_public

    def _public_call(name: str):
        return lambda *args, **kwargs: getattr(_public(), name)(*args, **kwargs)

    def _command_call(name: str):
        return lambda *args, **kwargs: getattr(_commands(), name)(*args, **kwargs)

    # Человек и запасной DNS (dns.spare) пишут одним адаптерам: одновременно — только один из них.
    apply_lock = threading.RLock()
    spare_watch: list = []
    engine_watch: list = []

    def _apply_choice(**request) -> dict:
        """Выбор человека; request: action ("provider", "auto", "doh_setting"), adapters, name, data, ipv6_available, proxy_mode, doh_enabled."""
        with apply_lock:
            result = _apply(**request)
            if request.get("action") in ("provider", "auto") and int(getattr(result.get("plan"), "success_count", 0) or 0):
                from dns import spare

                if spare.forget(request.get("adapters")) and result.get("state") is not None:
                    result = {**result, "state": _public().load_page_state()}  # в прежнем состоянии запасной ещё значился
            return result

    def _spare_step(tell=None) -> float:
        from dns.runtime import load_state
        from dns.spare import SpareWatch

        if not spare_watch:
            spare_watch.append(SpareWatch(load_state=load_state, apply=_apply, lock=apply_lock, tell=tell or (lambda _event: None)))
        return spare_watch[0].step()

    def _windows_doh() -> bool:
        from dns.system_dns import is_doh_supported

        return bool(is_doh_supported())

    def _engine_upgrade() -> str:
        from dns import engine_upgrade, local_proxy
        from dns.runtime import load_state
        from settings.store import get_dns_engine_upgrade, set_dns_engine_upgrade

        if not local_proxy.available() or not _windows_doh():
            return ""
        with apply_lock:
            return engine_upgrade.upgrade(load_state=load_state, apply=_apply, tried=get_dns_engine_upgrade(), remember=set_dns_engine_upgrade)

    def _engine_step(tell=None, bypass=None) -> bool:
        from dns import runtime
        from dns.engine_watch import EngineWatch
        from settings.store import get_dns_engine_lost, set_dns_engine_lost

        if not engine_watch:
            engine_watch.append(EngineWatch(adapters=runtime.adapters_on_engine, repair=runtime.repair_local_proxy,
                                            reset=runtime.reset_to_auto, lock=apply_lock, tell=tell or (lambda _why: None),
                                            lost=get_dns_engine_lost, remember=set_dns_engine_lost, give_back=runtime.give_back_to_engine,
                                            bypass=bypass or (lambda: True)))
        return engine_watch[0].step()

    def _apply(**request) -> dict:
        from dns.apply_choice import DnsApply

        public = _public()
        return DnsApply(
            **request,
            set_doh_enabled=public.set_doh_enabled,
            apply_dns=public.apply_dns,
            reset_to_auto=public.reset_to_auto,
            load_state=public.load_page_state,
            start_local_proxy=public.start_local_proxy,
            stop_local_proxy_if_unused=public.stop_local_proxy_if_unused,
            refresh_provider=public.refresh_provider_for_apply,
            windows_doh=_windows_doh(),
        ).execute()

    return DnsFeature(
        migrate_outdated_dns_addresses=lambda *args, **kwargs: _public().migrate_outdated_dns_addresses(*args, **kwargs),
        repair_local_dns_proxy=lambda *args, **kwargs: _public().repair_local_proxy(*args, **kwargs),
        adopt_zapret_dns_server=lambda: _public().adopt_zapret_dns_server(),
        refresh_zapret_dns_server=lambda: _public().refresh_zapret_dns_server(),
        adopt_provider_addresses=lambda: _public().adopt_provider_addresses(),
        refresh_provider_addresses=lambda: _public().refresh_provider_addresses(),
        provider_run_completed=lambda changes: _public().provider_run_completed(changes),
        spare_step=_spare_step,
        engine_step=_engine_step,
        engine_upgrade=_engine_upgrade,
        set_spare_enabled=_public_call("set_spare_enabled"),
        servers_in_use=_public_call("servers_in_use"),
        warm_page_data_cache=lambda *args, **kwargs: _public().warm_state(*args, **kwargs),
        consume_warmed_page_data=lambda *args, **kwargs: _public().consume_warmed_state(*args, **kwargs),
        # Странице нужен и итог прошлой проверки серверов на этой линии (dns.line_check).
        load_page_state=_public_call("load_page_state"),
        apply_choice=_apply_choice,
        set_doh_enabled=_public_call("set_doh_enabled"),
        flush_dns_cache=_public_call("flush_dns_cache"),
        measure_dns_latency=_public_call("measure_dns_latency"),
        check_dns_answering=_public_call("check_dns_answering"),
        is_isp_dns_warning_shown=_public_call("is_isp_dns_warning_shown"),
        mark_isp_dns_warning_shown=_public_call("mark_isp_dns_warning_shown"),
        save_custom_server=_public_call("save_custom_server"),
        delete_custom_server=_public_call("delete_custom_server"),
        duplicate_custom_server=_public_call("duplicate_custom_server"),
        run_dns_poisoning_check=_command_call("run_dns_poisoning_check"),
        save_dns_check_results=_command_call("save_dns_check_results"),
        run_domain_lookup=_command_call("run_domain_lookup"),
        run_server_check=_command_call("run_server_check"),
        load_past_domain_lookup=lambda log_file: _commands().load_past_domain_lookup(log_file),
        load_past_domain_lookup_report=lambda log_file: _commands().load_past_domain_lookup_report(log_file),
        load_past_dns_check_report=lambda log_file: _commands().load_past_dns_check_report(log_file),
        load_past_dns_check_text=lambda log_file: _commands().load_past_dns_check_text(log_file),
        load_past_server_check_report=lambda log_file: _commands().load_past_server_check_report(log_file),
        find_custom_server=lambda server_id: next(
            (
                server
                for server in _commands().load_custom_servers()
                if str(server.get("id") or "") == str(server_id or "")
            ),
            None,
        ),
    )
