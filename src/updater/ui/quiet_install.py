"""The update that installs itself while nobody is in the window: a small card in the corner and the command, no page."""

from __future__ import annotations

from log.log import log


def _in_use(window) -> bool:
    return bool(window.isVisible()) and not window.isMinimized() and bool(window.isActiveWindow())


def _card(window, version: str):
    """The card that stays on the screen while the old version is closed and the new one is not open yet."""
    from config.build_info import APP_VERSION
    from ui.navigation.text_sync import resolve_ui_language
    from updater.ui.restart_splash_spec import build_restart_splash_spec

    try:
        return build_restart_splash_spec(
            window, dialog_widget=None, current_version=APP_VERSION, target_version=version, language=resolve_ui_language(window),
            compact=True, take_focus=False,
        )
    except Exception as exc:
        log(f"Окно-продолжение не подготовлено: {exc}", "🔄 UPDATE")  # the update goes on without it
        return None


def install_quietly(window, version: str) -> bool:
    """False: the person is in the window and must see the whole update, the page does that."""
    from ui.given_commands import window_commands

    if _in_use(window):
        return False
    window_commands().submit("update install-quietly", version, attachment=_card(window, version))
    return True


__all__ = ["install_quietly"]
