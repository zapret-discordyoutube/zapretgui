from __future__ import annotations

from app.page_names import PageName
from ui.block_build import ensure_page_blocks
from ui.window_ui_session import get_window_ui_session
from utils.hidden_errors import hidden_error


def _get_loaded_page(window, page_name: PageName):
    session = get_window_ui_session(window)
    if session is None:
        return None
    return session.page_host.get_loaded_page(page_name)


def switch_page_tab(window, page_name: PageName, tab_key: str) -> bool:
    page = _get_loaded_page(window, page_name)
    if page is None:
        return False
    try:
        ensure_page_blocks(page)
        page.switch_to_tab(tab_key)
        return True
    except Exception:
        hidden_error()
        return False


__all__ = [
    "switch_page_tab",
]
