"""The presets and the profiles as the pages see them: every edit is a command (cli.commands.edits).

A page asks for a background worker ("create_…_worker"). The worker is made by the same code as before, but the edit inside it
goes through the command layer, because that code runs over this object instead of the core.
"""

from __future__ import annotations

from types import FunctionType, MethodType

from cli.bus import payload_of
from cli.commands.edits import PRESET_EDITS, PROFILE_EDITS, command_words


class _FeatureCommands:
    section = ""
    edits: tuple[str, ...] = ()

    def __init__(self, bus, core) -> None:
        self._bus = bus
        self._core = core

    def __getattr__(self, name: str):
        if name in self.edits:

            def _edit(*args, **kwargs):
                return payload_of(self._bus.dispatcher.dispatch(command_words(self.section, name), from_window=True, attachment=(args, kwargs)))

            return _edit
        if name.startswith("create_"):
            factory = vars(type(self._core)).get(name)
            if isinstance(factory, FunctionType):
                return MethodType(factory, self)
        return getattr(self._core, name)


class ProfileCommands(_FeatureCommands):
    section = "profile"
    edits = PROFILE_EDITS


class PresetsCommands(_FeatureCommands):
    section = "preset"
    edits = PRESET_EDITS


__all__ = ["PresetsCommands", "ProfileCommands"]
