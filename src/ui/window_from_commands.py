"""Gives the commands their hands in the window (cli.window_port): show, hide, open a page, take a picture."""

from __future__ import annotations


# pages without a place in the menu: the menu has no word for them
_INNER_TITLES = {
    "zapret2-preset-raw-editor": "Текст пресета", "zapret1-preset-raw-editor": "Текст пресета",
    "zapret2-profile-order": "Порядок профилей", "zapret1-profile-order": "Порядок профилей",
    "zapret2-preset-programs": "Программы пресета",
}


def _page_key(page_name) -> str:
    return page_name.name.lower().replace("_", "-")


def serve_window_commands(window, port, *, hide_to_tray, start_tour) -> None:
    from app.page_names import PageName
    from settings.dpi.launch_method import get_current_launch_method
    from ui.navigation.schema import is_page_allowed_for_method
    from ui.navigation.text_sync import get_nav_label
    from ui.window_adapter import get_current_page, get_loaded_page, show_page, show_window

    by_key = {_page_key(name): name for name in PageName}

    def _pages() -> list[dict]:
        method = get_current_launch_method(default="")
        return [
            {"name": key, "title": _INNER_TITLES.get(key) or get_nav_label(window, name)}
            for key, name in by_key.items() if is_page_allowed_for_method(name, method)
        ]

    def _state() -> dict:
        shown = get_current_page(window)
        page = next((key for key, name in by_key.items() if shown is not None and get_loaded_page(window, name) is shown), "")
        return {"visible": bool(window.isVisible()) and not window.isMinimized(), "page": page}

    def _shot(path: str) -> tuple[int, int] | None:
        picture = window.grab()
        return (picture.width(), picture.height()) if picture.save(path, "PNG") else None

    port.configure(
        show=lambda: show_window(window),
        hide=lambda: hide_to_tray(show_hint=False),
        state=_state,
        pages=_pages,
        open_page=lambda key: show_page(window, by_key[key], allow_internal=True),
        shot=_shot,
        tour=start_tour,
    )


__all__ = ["serve_window_commands"]
