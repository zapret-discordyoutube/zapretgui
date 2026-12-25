"""Edits of presets and profiles that only a page can word: a drag, a form, a text of an editor.

One hidden command per edit. The page gives the arguments as they are (attachment); the journal names the edit and its result.
What a person or an agent needs in words has commands of its own: cli.commands.presets, profiles, files.
"""

from __future__ import annotations

from cli.model import Command, CommandCall, CommandResult

PROFILE_EDITS = (
    "update_winws2_profile_settings", "update_profile_raw_text", "save_profile_list_file_text", "set_strategy_state",
    "move_profile_before", "move_profile_after", "move_profile_to_end", "move_profile_to_folder",
    "move_preset_profile_before", "move_preset_profile_after", "move_preset_profile_to_end",
    "create_user_profile", "update_user_profile", "delete_user_profile", "set_preset_program_rule",
    "set_wssize_enabled", "set_debug_log_enabled",
    "set_strategy_open_group", "set_strategy_grouping", "run_folder_action", "claim_display_order_notice",
)
PRESET_EDITS = (
    "create_preset", "duplicate_preset_by_file_name", "rename_preset_by_file_name", "delete_preset_by_file_name",
    "reset_preset_to_builtin_by_file_name", "reset_all_presets_to_builtin", "import_preset_from_file", "save_preset_source_by_file_name",
    "export_preset_plain_text", "bind_preset_remote_source", "unbind_preset_remote_source", "activate_preset_file",
    "update_url_bound_preset_from_file", "sync_remote_preset", "run_folder_action", "run_list_action", "publish_preset_content_changed",
    "open_user_presets_folder", "open_preset_source_file",
)


def command_words(section: str, method: str) -> list[str]:
    return [section, "edit", method.replace("_", "-")]


def _edit(section: str, method: str) -> Command:
    def _run(core, call: CommandCall) -> CommandResult:
        args, kwargs = call.attachment
        feature = core.profile if section == "profile" else core.presets
        return CommandResult("", payload=getattr(feature, method)(*args, **kwargs))

    return Command(tuple(command_words(section, method)), method.replace("_", " "), _run, changes=True, writes=True, hidden=True, window_only=True)


COMMANDS = (*(_edit("profile", name) for name in PROFILE_EDITS), *(_edit("preset", name) for name in PRESET_EDITS))

# The same in words, for a person and an agent. "": only the look of a list or a step inside another edit.
IN_WORDS = {
    "profile": {
        "update_winws2_profile_settings": "profile set", "update_profile_raw_text": "profile write", "save_profile_list_file_text": "profile sites",
        "set_strategy_state": "profile mark", "move_profile_before": "", "move_profile_after": "", "move_profile_to_end": "",
        "move_profile_to_folder": "profile folder", "move_preset_profile_before": "profile move", "move_preset_profile_after": "profile move",
        "move_preset_profile_to_end": "profile move", "create_user_profile": "profile new", "update_user_profile": "profile change",
        "delete_user_profile": "profile forget", "set_preset_program_rule": "preset programs", "set_wssize_enabled": "preset options",
        "set_debug_log_enabled": "preset options", "set_strategy_open_group": "", "set_strategy_grouping": "", "run_folder_action": "profile folder",
        "claim_display_order_notice": "",
    },
    "preset": {
        "create_preset": "preset new", "duplicate_preset_by_file_name": "preset copy", "rename_preset_by_file_name": "preset rename",
        "delete_preset_by_file_name": "preset delete", "reset_preset_to_builtin_by_file_name": "preset reset",
        "reset_all_presets_to_builtin": "preset reset-all", "import_preset_from_file": "preset import", "save_preset_source_by_file_name": "preset write",
        "export_preset_plain_text": "preset export", "bind_preset_remote_source": "preset link", "unbind_preset_remote_source": "preset unlink",
        "activate_preset_file": "preset select", "update_url_bound_preset_from_file": "preset sync", "sync_remote_preset": "preset sync",
        "run_folder_action": "preset folder", "run_list_action": "preset pin", "publish_preset_content_changed": "",
        "open_user_presets_folder": "open", "open_preset_source_file": "preset show",
    },
}
