"""What the DNS page and its checks press: commands of the program (cli.commands.dns) in background workers."""

from __future__ import annotations

from cli.bus import payload_of


class DnsCommands:
    def __init__(self, commands) -> None:
        self._commands = commands

    def _ask(self, name: str, word: str = "", **call):
        return payload_of(self._commands.run(name, word, **call))

    # ---- the page

    def consume_warmed_page_data(self):
        return payload_of(self._commands.peek("dns peek"))

    def create_page_load_worker(self, request_id: int, *, parent=None):
        from dns.page_workers import DnsPageLoadWorker

        return DnsPageLoadWorker(request_id, lambda: self._ask("dns status"), parent)

    def create_dns_apply_worker(self, request_id: int, *, action: str, adapters, parent=None, **request):
        from dns.page_workers import DnsApplyWorker

        adapters = list(adapters or ())
        if action == "auto":
            call = lambda: self._ask("dns auto", attachment=adapters)  # noqa: E731
        else:
            call = lambda: self._ask("dns set", attachment={"action": action, "adapters": adapters, **request})  # noqa: E731
        return DnsApplyWorker(request_id, apply=call, parent=parent)

    def set_doh_enabled(self, value: bool) -> None:
        self._commands.submit("dns doh", "on" if value else "off")

    def create_dns_flush_cache_worker(self, request_id: int, *, language: str = "ru", parent=None):
        from dns.page_workers import DnsFlushCacheWorker

        return DnsFlushCacheWorker(request_id, language=language, flush_dns_cache=lambda: self._ask("dns flush"), parent=parent)

    def create_dns_latency_worker(self, request_id: int, *, servers, parent=None):
        from dns.page_workers import DnsLatencyWorker

        return DnsLatencyWorker(request_id, servers=servers, measure_dns_latency=lambda items: self._ask("dns speed", attachment=items), parent=parent)

    def create_dns_answering_worker(self, request_id: int, *, address: str, parent=None):
        from dns.page_workers import DnsAnsweringWorker

        return DnsAnsweringWorker(request_id, address=address, check_dns_answering=lambda item: self._ask("dns who", item), parent=parent)

    def create_isp_dns_warning_worker(self, request_id: int, *, adapters, language: str = "ru", parent=None):
        from dns.page_workers import DnsIspWarningWorker

        return DnsIspWarningWorker(
            request_id,
            adapters=adapters,
            language=language,
            is_isp_dns_warning_shown=lambda: self._ask("dns notice"),
            mark_isp_dns_warning_shown=lambda: self._ask("dns notice", flags=("--seen",)),
            parent=parent,
        )

    # ---- own servers

    def find_custom_server(self, server_id: str):
        return payload_of(self._commands.peek("dns own find", str(server_id or "")))

    def create_custom_server_worker(self, request_id: int, *, action: str, server=None, server_id: str = "", parent=None):
        """"save" (server), "delete" or "duplicate" (server_id)."""
        from dns.page_workers import DnsCustomServerWorker

        if action == "save":
            record = dict(server or {})
            run = lambda cancel: self._ask("dns own save", attachment={"server": record, "cancel": cancel})  # noqa: E731
        else:
            name = {"delete": "dns own delete", "duplicate": "dns own copy"}[action]
            run = lambda _cancel: self._ask(name, options={"--id": server_id})  # noqa: E731
        return DnsCustomServerWorker(request_id, action=run, parent=parent)

    # ---- the three checks

    def create_dns_check_worker(self, request_id: int):
        from dns.dns_check_worker import DNSCheckWorker

        return DNSCheckWorker(request_id, run_dns_poisoning_check=lambda **hooks: self._ask("dns check", attachment=hooks))

    def create_dns_check_save_worker(self, request_id: int, *, file_path: str, plain_text: str, parent=None):
        from dns.dns_check_worker import DNSCheckSaveWorker

        return DNSCheckSaveWorker(
            request_id, file_path=file_path, plain_text=plain_text,
            save_dns_check_results=lambda **report: self._ask("dns check-save", attachment=report), parent=parent,
        )

    def create_domain_lookup_worker(self, request_id: int, *, target: str, use_external: bool = True, parent=None):
        from dns.domain_lookup_worker import DomainLookupWorker

        def _lookup(site: str, *, use_external: bool, **hooks):
            return self._ask("dns domain", site, flags=() if use_external else ("--no-external",), attachment=hooks)

        return DomainLookupWorker(request_id, target=target, use_external=use_external, run_domain_lookup=_lookup, parent=parent)

    def create_server_check_worker(self, request_id: int, *, parent=None):
        from dns.server_check_worker import ServerCheckWorker

        return ServerCheckWorker(request_id, run_server_check=lambda **hooks: self._ask("dns servers", attachment=hooks), parent=parent)

    def _past(self, kind: str, log_file):
        return payload_of(self._commands.dispatcher.dispatch(["dns", "past", kind], from_window=True, attachment=log_file))

    def load_past_domain_lookup(self, log_file) -> str:
        return self._past("domain-text", log_file)

    def load_past_domain_lookup_report(self, log_file):
        return self._past("domain", log_file)

    def load_past_dns_check_report(self, log_file):
        return self._past("check", log_file)

    def load_past_dns_check_text(self, log_file) -> str:
        return self._past("check-text", log_file)

    def load_past_server_check_report(self, log_file):
        return self._past("servers", log_file)


__all__ = ["DnsCommands"]
