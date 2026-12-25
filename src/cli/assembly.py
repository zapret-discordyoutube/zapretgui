"""Builds the command layer over an assembled core."""

from __future__ import annotations

from cli.bus import CommandBus
from cli.core_port import CliCore
from cli.dispatcher import Dispatcher
from cli.server import CommandServer


def build_command_bus(*, features, state) -> CommandBus:
    core = CliCore(
        presets=features.presets,
        profile=features.profile,
        runtime=features.runtime,
        hosts=features.hosts,
        dns=features.dns,
        dpi_settings=features.dpi_settings,
        program_settings=features.program_settings,
        telegram_proxy=features.telegram_proxy,
        fakes=features.fakes,
        blockcheck=features.blockcheck,
        orchestra=features.orchestra,
        premium=features.premium,
        logs=features.logs,
        updater=features.updater,
        appearance=features.appearance,
        ui_state=state.ui,
    )
    return CommandBus(Dispatcher(core))


def start_command_server(commands: CommandBus) -> CommandServer | None:
    """Opens the door for zapret-cli. None: the system did not give the channel, the reason is in the log."""
    from platforms import current

    server = CommandServer(current().command_channel, commands.dispatcher)
    return server if server.start() else None


__all__ = ["build_command_bus", "start_command_server"]
