"""Backend for systems the program does not support: safe answers, no windows."""

from __future__ import annotations

import threading
from typing import Callable, Sequence

from platforms.factory_engine import FactoryEngine
from platforms.no_tray import NoTrayManager
from platforms.netprobe_types import HOP_UNSUPPORTED, DnsAnswer, PingResult, TraceHopResult
from platforms.base import (
    GuiAutostartResult,
    InstanceLock,
    MessageKind,
    NoWorkingSet,
    Platform,
    ProcessSnapshotError,
    SystemSupport,
    print_to_stderr,
)


class _StderrMessageBox:
    def show(self, title: str, message: str, kind: MessageKind = MessageKind.ERROR) -> None:
        print_to_stderr(title, message)


class _NoPrivileges:
    gui_needs_elevation = False

    def is_elevated(self) -> bool:
        return False

    def relaunch_elevated(self, executable: str, args: Sequence[str]) -> bool:
        return False


class _NoSingleInstance:
    def acquire(self, name: str) -> InstanceLock:
        return InstanceLock(already_running=False)

    def create_show_signal(self) -> bool:
        return False

    def signal_running_instance(self) -> bool:
        return False

    def start_show_watcher(
        self, callback: Callable[[], None], *, wait_fn: Callable[[], int] | None = None
    ) -> threading.Thread | None:
        return None


class _NoCommandChannel:
    def open(self) -> str:
        return "на этой системе команд нет"

    def accept(self):
        return None

    def connect(self):
        raise OSError("на этой системе команд нет")

    def close(self) -> None:
        return None


class _NoServices:
    def is_running(self, name: str) -> bool:
        return False

    def start(self, name: str, timeout: float = 10) -> bool:
        return False

    def of_processes(self, pids) -> dict[int, tuple[str, bool]]:
        return {}

    def stop_autostart(self, name: str) -> bool:
        return False


class _NoProcesses:
    def hidden_process_options(self) -> dict:
        return {}

    def list_processes(self) -> list[tuple[int, str]]:
        return []

    def list_processes_strict(self) -> list[tuple[int, str]]:
        raise ProcessSnapshotError("no process access on this system")

    def command_line(self, pid: int) -> str:
        return ""

    def exe_path(self, pid: int) -> str:
        return ""

    def module_paths(self, pid: int, *, max_snapshot_attempts: int = 3) -> list[str]:
        return []

    def start_time(self, pid: int) -> float:
        return 0.0

    def kill(self, pid: int, wait_timeout_ms: int = 3000) -> bool:
        return False


class _NoNetProbe:
    def ping_ipv4_host(self, host, *, count, timeout_ms, resolved_ip=None, cancelled=None) -> PingResult:
        return PingResult(ok=False, sent=max(0, int(count)), error_code="UNSUPPORTED", detail="no network probes here")

    def ping_ipv6(self, ip, *, count, timeout_ms, cancelled=None) -> PingResult:
        return PingResult(ok=False, sent=max(0, int(count)), error_code="UNSUPPORTED", detail="no network probes here")

    def trace_hop_ipv4(self, ip, ttl, *, timeout_ms) -> TraceHopResult:
        return TraceHopResult(HOP_UNSUPPORTED)

    def query_ipv4(self, name, *, timeout, cancelled=None) -> DnsAnswer:
        return DnsAnswer(status=-1, detail="no DNS probe on this system")

    def system_dns_servers(self) -> tuple[str, ...]:
        return ()

    def tcp_server_window(self, ip, *, port=443, timeout=4.0) -> int | None:
        return None

    def hosts_file_path(self) -> str:
        return ""


class _NoAutostart:
    def enable(self, executable: str, *, status_cb=None) -> GuiAutostartResult:
        return GuiAutostartResult(success=False, message="autostart is not available on this system")

    def disable(self) -> GuiAutostartResult:
        return GuiAutostartResult(success=True)

    def ensure_current(self, executable: str) -> bool:
        return False


class _NoDesktop:
    def user_idle_ms(self) -> int | None:
        return None

    def uses_qt_file_drop(self) -> bool:
        return True

    def prepare_first_window(self) -> None:
        return None

    def answer_for_taskbar(self, win32_utils) -> None:
        return None

    def bind_window(self, window) -> bool:
        return False

    def take_foreground(self, window) -> None:
        return None

    def remove_window_border(self, window) -> None:
        return None

    def apply_window_accent(self, effect, window) -> None:
        return None

    def set_precise_clock(self, enabled: bool) -> None:
        return None

    def mouse_buttons_down(self) -> tuple[bool, bool]:
        return False, False

    def dropped_file_paths(self, message):
        return None

    def create_drag_hover_detector(self, window, *, on_hover_start, on_hover_end):
        return None

    def handle_native_event(self, window, message) -> bool:
        return False

    def cloak_until_painted(self, window):
        return None

    def install_theme_watcher(self, app, window):
        return None


class _NoTray:
    def create_manager(self, *, window_port, icon_path: str, app_version: str, tray_feature):
        return NoTrayManager(
            window_port=window_port, icon_path=icon_path, app_version=app_version, tray_feature=tray_feature
        )


class _NoSystemSettings:
    def accent_color(self) -> str | None:
        return None

    def url_scheme_handler_registered(self, scheme: str) -> bool:
        return False

    def default_browser_id(self) -> str:
        return ""

    def proxy_settings(self) -> tuple[str, str]:
        return "", ""

    def browser_paths(self) -> list[str]:
        return []


class _NoDns:
    def list_interfaces(self):
        return []

    def internet_route(self):
        from platforms.dns_types import InternetRoute

        return InternetRoute()

    def read_static_dns(self, guid):
        from platforms.dns_types import StaticDns

        return StaticDns()

    def write_dns(self, guid, servers, *, ipv6, doh_templates=None):
        from platforms.dns_types import DnsBackendError

        raise DnsBackendError("DNS cannot be changed on this system")

    def flush_resolver_cache(self) -> bool:
        return False

    def is_doh_supported(self) -> bool:
        return False


class _NoHostsFile:
    encoding = "utf-8"

    def default_path(self):
        from pathlib import Path

        return Path("hosts")

    def is_read_only(self, path) -> bool:
        return False

    def write(self, path, data: bytes) -> None:
        raise PermissionError("the hosts file cannot be changed on this system")

    def check_name(self, path):
        return True, None

    def can_write(self, path) -> None:
        raise PermissionError("the hosts file cannot be changed on this system")

    def restore_access(self, path):
        return False, "Nothing to restore on this system."


class _NoUpdates:
    platform_key = "windows"
    package_suffix = ".exe"

    def install_package(self, path) -> tuple[bool, str]:
        return False, "Updates are not available on this system."


class _NoLaunch:
    def process_creation_unix_seconds(self) -> float | None:
        return None

    def system_support(self) -> SystemSupport:
        return SystemSupport(supported=True)

    def source_launch_message(self) -> str:
        return "Запуск приложения из исходников запрещён."

    def prepare_process(self) -> None:
        return None


PLATFORM = Platform(
    name="stub",
    messages=_StderrMessageBox(),
    privileges=_NoPrivileges(),
    single_instance=_NoSingleInstance(),
    services=_NoServices(),
    launch=_NoLaunch(),
    processes=_NoProcesses(),
    netprobe=_NoNetProbe(),
    autostart=_NoAutostart(),
    desktop=_NoDesktop(),
    tray=_NoTray(),
    system_settings=_NoSystemSettings(),
    dns=_NoDns(),
    hosts=_NoHostsFile(),
    updates=_NoUpdates(),
    engine=FactoryEngine(),
    working_set=NoWorkingSet(),
    command_channel=_NoCommandChannel(),
)


def make_platform(**overrides) -> Platform:
    """A complete ``Platform`` for tests: the stub backend with the given fields replaced."""
    from dataclasses import replace

    return replace(PLATFORM, **overrides)
