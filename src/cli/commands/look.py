"""look …: the look of the window. The page «Оформление» and the tray save through the same command."""

from __future__ import annotations

import re

from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from settings import schema

_SWITCH = {"on": True, "off": False}
_COLOR = re.compile(r"#[0-9a-f]{6}")
# The word a person types -> (the action of settings.appearance, what it is).
LOOK = {
    "theme": ("display_mode", f"тема: {', '.join(sorted(schema.VALID_DISPLAY_MODES))}"),
    "language": ("ui_language", f"язык: {', '.join(sorted(schema.VALID_UI_LANGUAGES))}"),
    "background": ("background_preset", f"фон: {', '.join(sorted(schema.VALID_BACKGROUND_PRESETS))} (кроме standard: Premium)"),
    "background-picture": ("rkn_background", "картинка фона rkn_chan"),
    "opacity": ("window_opacity", "непрозрачность окна, 0-100"),
    "accent": ("accent_color", "цвет акцента: #RRGGBB"),
    "accent-from-windows": ("follow_windows_accent", "брать цвет акцента из Windows"),
    "tint": ("tinted_background", "тонировать фон цветом акцента"),
    "tint-strength": ("tinted_intensity", f"сила тонировки, 0-{schema.MAX_TINTED_INTENSITY}"),
    "icons": ("sidebar_icon_style", f"значки меню: {', '.join(sorted(schema.VALID_SIDEBAR_ICON_STYLES))}"),
    "animations": ("animations_enabled", "анимации"),
    "live-animations": ("live_animations_enabled", "лёгкие анимации"),
    "smooth-scroll": ("smooth_scroll_enabled", "плавная прокрутка"),
    "editor-smooth-scroll": ("editor_smooth_scroll_enabled", "плавная прокрутка в редакторах"),
    "garland": ("garland_enabled", "гирлянда (Premium)"),
    "snowflakes": ("snowflakes_enabled", "снежинки (Premium)"),
}
_CHOICES = {
    "display_mode": schema.VALID_DISPLAY_MODES,
    "ui_language": schema.VALID_UI_LANGUAGES,
    "background_preset": schema.VALID_BACKGROUND_PRESETS,
    "sidebar_icon_style": schema.VALID_SIDEBAR_ICON_STYLES,
}
_NUMBERS = {"window_opacity": 100, "tinted_intensity": schema.MAX_TINTED_INTENSITY}


def _shown(value: object) -> str:
    return ("on" if value else "off") if isinstance(value, bool) else str(value if value is not None else "")


def list_look(core, _call: CommandCall) -> CommandResult:
    plan = core.appearance.load()
    rows = [{"name": name, "value": getattr(plan, action), "about": about} for name, (action, about) in LOOK.items()]
    width = max(map(len, LOOK))
    return CommandResult("\n".join(f"{row['name'].ljust(width)}  {_shown(row['value'])}  — {row['about']}" for row in rows), {"look": rows}, payload=plan)


def _value(name: str, action: str, word: str) -> object:
    if action in _CHOICES:
        if word.casefold() in _CHOICES[action]:
            return word.casefold()
        raise CommandFailed(f"{name}: одно из {', '.join(sorted(_CHOICES[action]))}.", code=EXIT_USAGE)
    if action in _NUMBERS:
        if word.isascii() and word.isdigit() and int(word) <= _NUMBERS[action]:
            return int(word)
        raise CommandFailed(f"{name}: число от 0 до {_NUMBERS[action]}.", code=EXIT_USAGE)
    if action == "accent_color":
        if _COLOR.fullmatch(word.casefold()):
            return word.casefold()
        raise CommandFailed(f"{name}: цвет вида #1a73e8.", code=EXIT_USAGE)
    if action == "rkn_background":
        from settings.appearance_backgrounds import get_rkn_background_options

        known = [path for path, _title in get_rkn_background_options()]
        if word in known:
            return word
        raise CommandFailed(f"{name}: одно из {', '.join(known)}.", code=EXIT_USAGE)
    if word.casefold() in _SWITCH:
        return _SWITCH[word.casefold()]
    raise CommandFailed(f"{name}: on или off.", code=EXIT_USAGE)


def _needs_premium(core, action: str, value: object) -> bool:
    from settings.appearance import PREMIUM_BACKGROUND_PRESETS

    paid = value in PREMIUM_BACKGROUND_PRESETS if action == "background_preset" else action in {"garland_enabled", "snowflakes_enabled"} and bool(value)
    return paid and not bool(core.ui_state.snapshot().subscription_is_premium)


def _steps(action: str, value: object) -> list[tuple[str, object]]:
    """What one word means: the page presses the same two switches one after another."""
    steps = [(action, value)]
    if action == "background_preset" and value in {"amoled", "rkn_chan"}:
        steps.append(("display_mode", "dark"))  # these backgrounds exist only in the dark theme
    if action == "follow_windows_accent" and value:
        from settings.appearance import load_windows_system_accent

        color = load_windows_system_accent().hex_color
        if color:
            steps.append(("accent_color", color))
    return steps


def set_look(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:  # the page and the tray show the change themselves
        action, value = call.attachment
        return CommandResult("", {"action": action}, payload=core.appearance.save(action, value))
    if len(call.words) != 2 or call.words[0].casefold() not in LOOK:
        raise CommandFailed(f"look set <имя> <значение>. Имена: {', '.join(LOOK)}.", code=EXIT_USAGE)
    name = call.words[0].casefold()
    action, _about = LOOK[name]
    value = _value(name, action, call.words[1])
    if _needs_premium(core, action, value):
        raise CommandFailed("Это оформление доступно с Premium.", data={"premium": False})
    for step_action, step_value in _steps(action, value):
        core.appearance.save(step_action, step_value)
        core.in_window_thread(lambda a=step_action, v=step_value: core.appearance.tell_followers(a, v))
    return CommandResult(f"{name} = {_shown(value)}.", {"name": name, "value": value})


COMMANDS = (
    Command(("look", "list"), "оформление окна: тема, фон, цвета, анимации", list_look),
    Command(("look", "set"), "изменить оформление", set_look, usage="<имя> <значение>", takes_words=True, changes=True),
)
