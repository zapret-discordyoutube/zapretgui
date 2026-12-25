"""Shows a change of the look that did not come from the page «Оформление»: zapret-cli look set.

The page paints its own changes at once; here the command has saved the value already, and the window only catches up.
"""

from __future__ import annotations


def apply_display_mode(window, mode: str) -> None:
    from qfluentwidgets import Theme, setTheme

    from ui.theme import apply_window_background

    themes = {"light": Theme.LIGHT, "dark": Theme.DARK, "system": Theme.AUTO}
    if mode in themes:
        setTheme(themes[mode])
    if window is not None:
        apply_window_background(window)


def set_theme_color_if_changed(color) -> bool:
    """Меняет акцент программы, только если он действительно другой.

    setThemeColor заново применяет стиль к каждому виджету qfluentwidgets во
    всей программе, даже когда цвет прежний: при паре тысяч виджетов это
    сотни миллисекунд работы GUI-потока. Страница «Оформление» при сборке
    выставляет сохранённый акцент, который запуск программы уже применил, —
    то есть перекрашивала всю программу в тот же цвет.
    """
    from PyQt6.QtGui import QColor
    from qfluentwidgets import setThemeColor
    from qfluentwidgets.common.config import qconfig

    current = QColor(qconfig.get(qconfig.themeColor))
    if current.isValid() and current.rgba() == QColor(color).rgba():
        return False
    setThemeColor(color)
    return True


def _accent(actions, value) -> None:
    from PyQt6.QtGui import QColor

    set_theme_color_if_changed(QColor(str(value)))
    actions.on_background_refresh_needed()


def follow_look(window, appearance, actions) -> None:
    """``actions`` are the page actions of the window (main.window_page_actions)."""
    show = {
        "display_mode": lambda value: apply_display_mode(window, value),
        "ui_language": actions.on_ui_language_changed,
        "background_preset": actions.on_background_preset_changed,
        "rkn_background": lambda _value: actions.on_background_refresh_needed(),
        "tinted_background": lambda _value: actions.on_background_refresh_needed(),
        "tinted_intensity": lambda _value: actions.on_background_refresh_needed(),
        "accent_color": lambda value: _accent(actions, value),
        "window_opacity": actions.on_opacity_changed,
        "animations_enabled": actions.on_animations_changed,
        "smooth_scroll_enabled": actions.on_smooth_scroll_changed,
        "editor_smooth_scroll_enabled": actions.on_editor_smooth_scroll_changed,
        "sidebar_icon_style": actions.on_sidebar_icon_style_changed,
        "garland_enabled": actions.set_garland_enabled,
        "snowflakes_enabled": actions.set_snowflakes_enabled,
    }

    def _on_change(action: str, value) -> None:
        from app.page_names import PageName
        from ui.window_adapter import send_page_command

        if action in show:
            show[action](value)
        send_page_command(window, PageName.APPEARANCE, "look_changed", {}, ensure=False)

    appearance.follow(_on_change)


__all__ = ["apply_display_mode", "follow_look", "set_theme_color_if_changed"]
