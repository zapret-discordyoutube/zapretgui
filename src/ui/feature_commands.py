"""The presets and the profiles as the pages see them: every edit is a command (cli.commands.edits).

A page asks for a background worker ("create_…_worker"). The worker is made by the same code as before, but the edit inside it
goes through the command layer, because that code runs over this object instead of the core.
"""

from __future__ import annotations

from cli.bus import payload_of
from cli.commands.edits import PRESET_EDITS, PROFILE_EDITS, command_words
from ui.section_commands import CommandAdapter


class _FeatureCommands(CommandAdapter):
    edits: tuple[str, ...] = ()

    def __getattr__(self, name: str):
        if name in self.edits:
            words = command_words("preset" if self.section == "presets" else self.section, name)

            def _edit(*args, **kwargs):
                return payload_of(self._bus.dispatcher.dispatch(words, from_window=True, attachment=(args, kwargs)))

            return _edit
        return super().__getattr__(name)


class ProfileCommands(_FeatureCommands):
    section = "profile"
    edits = PROFILE_EDITS


class PresetsCommands(_FeatureCommands):
    section = "presets"
    edits = PRESET_EDITS


__all__ = ["PresetsCommands", "ProfileCommands"]
