"""mode show / set and settings list / set: how the bypass works and the switches of the program."""

from __future__ import annotations

from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult

# The word a person types -> (the action of program_settings, what it is).
SETTINGS = {
    "start-bypass-with-program": ("auto_dpi", "запускать обход вместе с программой"),
    "start-program-with-system": ("gui_autostart", "запускать программу вместе с системой"),
    "close-button": ("tray_close_mode", "что делает крестик окна: normal, minimize_and_close или minimize_only"),
    "defender-off": ("defender_disabled", "выключить Windows Defender"),
    "block-max": ("max_block", "запретить установку мессенджера MAX"),
    "block-state-media": ("state_media_block", "закрыть сайты государственных СМИ"),
    "restart-discord": ("discord_restart", "перезапускать Discord при включении и выключении обхода"),
}
_FIELDS = {
    "auto_dpi": "auto_dpi_enabled",
    "gui_autostart": "gui_autostart_enabled",
    "tray_close_mode": "tray_close_mode",
    "defender_disabled": "defender_disabled",
    "max_block": "max_blocked",
    "state_media_block": "russian_state_media_blocked",
}
_SWITCH = {"on": True, "off": False}


def _setting(snapshot, action: str) -> object:
    if action == "discord_restart":  # lives beside the snapshot of the program settings
        from discord.discord_restart import get_discord_restart_setting

        return bool(get_discord_restart_setting(default=True))
    return getattr(snapshot, _FIELDS[action])


def _save(core, action: str, value: object, **kwargs):
    if action == "discord_restart":
        from discord.discord_restart import set_discord_restart_setting

        return set_discord_restart_setting(bool(value))
    return core.program_settings.save_program_setting(action, value, **kwargs)


# ---- the mode


def _short(method: str) -> str:
    return str(method or "").removesuffix("_mode")


def show_mode(core, _call: CommandCall) -> CommandResult:
    from settings.mode import ALL_LAUNCH_METHODS
    from winws_runtime.launch_control import mode_label_for_launch_method

    initial = core.dpi_settings.load_initial_state()
    method = str(initial.launch_method)
    data = {"mode": _short(method), "modes": sorted(_short(item) for item in ALL_LAUNCH_METHODS)}
    return CommandResult(f"Режим: {mode_label_for_launch_method(method)} ({_short(method)})", data, payload={"initial": initial})


def set_mode(core, call: CommandCall) -> CommandResult:
    from program_settings.public import is_auto_dpi_enabled
    from settings.mode import ALL_LAUNCH_METHODS, normalize_launch_method
    from winws_runtime.launch_control import mode_label_for_launch_method

    wanted = call.text.casefold()
    known = {_short(item): item for item in ALL_LAUNCH_METHODS}
    method = known.get(_short(wanted))
    if method is None or normalize_launch_method(method) != method:  # Linux has only one of them
        raise CommandFailed(f"Нет режима «{call.text}»: есть {', '.join(sorted(known))}.", code=EXIT_USAGE)
    before = core.dpi_settings.get_launch_method()
    applied = core.dpi_settings.apply_launch_method(method)
    autostart = bool(is_auto_dpi_enabled())
    if applied != before or call.from_window:
        # the switch stops the old engine and starts the new one: its timers live in the window thread
        core.in_window_thread(
            lambda: core.runtime.handle_launch_method_changed(applied, autostart_enabled=autostart, set_status=core.ui_state.set_last_status_message)
        )
    payload = {"launch_method": applied, "visibility": core.dpi_settings.describe_visibility(applied), "autostart_enabled": autostart}
    return CommandResult(f"Режим: {mode_label_for_launch_method(applied)}.", {"mode": _short(applied), "already": applied == before}, payload=payload)


# ---- the switches of the program


def _shown(value: object) -> str:
    return {True: "on", False: "off"}.get(value, str(value)) if isinstance(value, bool) else str(value)


def list_settings(core, _call: CommandCall) -> CommandResult:
    snapshot = core.program_settings.load_program_settings_snapshot()
    rows = [
        {"name": name, "value": _setting(snapshot, action), "about": about}
        for name, (action, about) in SETTINGS.items()
    ]
    width = max(len(row["name"]) for row in rows)
    text = "\n".join(f"{row['name'].ljust(width)}  {_shown(row['value'])}  — {row['about']}" for row in rows)
    return CommandResult(text, {"settings": rows}, payload=snapshot)


def set_setting(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:  # the switch of the page, with its line of progress
        result = _save(core, call.attachment["action"], call.attachment["value"], status_callback=call.attachment.get("status"))
        return CommandResult("", {"action": call.attachment["action"]}, payload=result)
    if len(call.words) != 2 or call.words[0].casefold() not in SETTINGS:
        raise CommandFailed(f"settings set <имя> <значение>. Имена: {', '.join(SETTINGS)}.", code=EXIT_USAGE)
    name, word = call.words[0].casefold(), call.words[1].casefold()
    action, about = SETTINGS[name]
    if action == "tray_close_mode":
        from core.runtime.program_settings_runtime_service import VALID_TRAY_CLOSE_MODES

        value: object = word
        if word not in VALID_TRAY_CLOSE_MODES:
            raise CommandFailed(f"{name}: одно из {', '.join(sorted(VALID_TRAY_CLOSE_MODES))}.", code=EXIT_USAGE)
    elif word in _SWITCH:
        value = _SWITCH[word]
    else:
        raise CommandFailed(f"{name}: on или off.", code=EXIT_USAGE)
    result = _save(core, action, value)
    # the pages that are open show the new value too
    snapshot = core.program_settings.load_program_settings_snapshot()
    core.in_window_thread(lambda: core.program_settings.publish_program_settings_snapshot(snapshot))
    now = _setting(snapshot, action)
    data = {"name": name, "value": now}
    if now != value:
        raise CommandFailed(str(getattr(result, "content", "") or f"Не получилось: {about}."), data=data)
    return CommandResult(f"{name} = {_shown(now)} ({about}).", data)


def remember_close(core, call: CommandCall) -> CommandResult:
    return CommandResult("", payload=core.program_settings.remember_tray_close_mode(call.text or "normal"))


def is_admin(core, _call: CommandCall) -> CommandResult:
    admin = bool(core.program_settings.is_user_admin())
    return CommandResult("Права администратора есть." if admin else "Прав администратора нет.", {"admin": admin}, payload=admin)


def save_ui_state(core, call: CommandCall) -> CommandResult:
    return CommandResult("", payload=core.program_settings.save_ui_state_settings(call.attachment))


def publish(core, call: CommandCall) -> CommandResult:
    return CommandResult("", payload=core.program_settings.publish_program_settings_snapshot(call.attachment))


def follow(core, call: CommandCall) -> CommandResult:
    """An open page hears about every change, whoever made it."""
    core.program_settings.attach_program_settings_runtime(call.attachment["owner"], apply_snapshot_fn=call.attachment["apply"])
    return CommandResult("")


COMMANDS = (
    Command(("mode", "show"), "режим работы: zapret2, zapret1 или orchestra", show_mode),
    Command(("mode", "set"), "сменить режим работы", set_mode, usage="<режим>", takes_words=True, changes=True),
    Command(("settings", "list"), "настройки программы и их значения", list_settings),
    Command(("settings", "set"), "изменить настройку программы", set_setting, usage="<имя> <значение>", takes_words=True, changes=True),
    Command(("settings", "admin"), "есть ли у программы права администратора", is_admin, hidden=True),
    Command(("settings", "remember-close"), "что делает крестик окна, в памяти", remember_close, takes_words=True, hidden=True),
    Command(("settings", "publish"), "показать страницам новые значения", publish, hidden=True),
    Command(("settings", "follow"), "страница следит за значениями", follow, hidden=True),
    Command(("settings", "ui-state"), "вид окна", save_ui_state, hidden=True),
)
