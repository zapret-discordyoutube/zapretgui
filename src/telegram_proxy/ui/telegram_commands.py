"""What the pages of Telegram Proxy press: commands (cli.commands.telegram).

Starting, stopping, saving a setting, the checks and the hosts file are commands. The manager with its counters and signals and
the texts are only read.
"""

from __future__ import annotations

from types import SimpleNamespace

from cli.bus import payload_of
from ui.section_commands import CommandAdapter


class TelegramProxyCommands(CommandAdapter):
    section = "telegram_proxy"

    def copy_text(self, *args, **kwargs):
        from PyQt6.QtGui import QGuiApplication

        clipboard = QGuiApplication.clipboard()

        def _write(text: str) -> None:
            if clipboard is None:
                raise RuntimeError("clipboard unavailable")
            clipboard.setText(text)

        return self._core.copy_text(*args, clipboard_writer=_write, **kwargs)

    def proxy_link(self, *, device: bool = False, **form) -> str:
        """The link with what stands in the fields now; empty: this computer has no address for another device."""
        words = ["telegram", "link", *(("--device",) if device else ())]
        return str(self._bus.dispatcher.dispatch(words, from_window=True, attachment=form).data.get("link") or "")

    def device_address(self, host: str) -> str:
        return str(self._bus.peek("telegram address", attachment=str(host or "")).data.get("address") or "")

    def open_log_file(self, *args, **kwargs):
        return self._run("telegram open-log", attachment=(args, kwargs))

    def open_external_link(self, *args, **kwargs):
        return self._run("telegram open-link", attachment=(args, kwargs))

    def run_diagnostics(self, *, proxy_port: int, progress_callback=None) -> str:
        return self._run("telegram check", attachment=(proxy_port, progress_callback))

    def check_cloudflare_connectivity(self, kind: str, domains, *, timeout: float = 6.0):
        return self._run("telegram check-cloudflare", kind, attachment=(domains, timeout))

    def check_relay_reachable(self, *, timeout: float = 5.0) -> dict:
        return self._run("telegram relay", attachment=timeout)

    def create_upstream_apply_worker(self, *, manager, parent=None):
        applied = SimpleNamespace(apply_upstream_config=lambda _config: self._bus.run("telegram apply-upstream").ok)
        return self._core.create_upstream_apply_worker(manager=applied, parent=parent)

    def create_start_worker(self, *, manager=None, parent=None):
        # --step: the page remembers "enabled" itself, together with its other settings
        return self._core.create_start_worker(start=lambda: self._bus.run("telegram start", flags=("--step",)).ok, parent=parent)

    def create_stop_runtime_worker(self, *, manager=None, emit_status: bool = False, parent=None):
        flags = ("--step",) if emit_status else ("--step", "--quiet")
        return self._core.create_stop_runtime_worker(stop=lambda: payload_of(self._bus.run("telegram stop", flags=flags)), parent=parent)

    def request_settings_save(self, action: str, **values) -> None:
        payload_of(self._bus.peek("telegram set", attachment={"action": action, **values}))

    def create_hosts_worker(self, request_id: int, *, action: str, parent=None):
        return self._core.create_hosts_worker(
            request_id, action=action, run_action=lambda word: payload_of(self._bus.run("telegram hosts", word)), parent=parent,
        )


__all__ = ["TelegramProxyCommands"]
