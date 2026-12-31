from __future__ import annotations

from PyQt6.QtCore import QTimer

from ui.navigation.search import update_titlebar_search_width
from app.page_names import PageName
from ui.window_ui_session import get_window_ui_session
from utils.hidden_errors import hidden_error


def show_page(window, page_name: PageName, *, allow_internal: bool = False, up: bool = False) -> bool:
    """Показывает страницу. ``up=True`` — ссылка «наверх» (строка пути, «Отмена»,
    возврат после сохранения): если человек пришёл как раз с этой страницы, это
    шаг «назад» по журналу, а не новый шаг вперёд."""
    session = get_window_ui_session(window)
    if session is None:
        return False
    host = session.page_host
    if up:
        return host.navigation_history.navigate_up(
            page_name,
            lambda: host.show_page(page_name, allow_internal=allow_internal),
        )
    return host.show_page(page_name, allow_internal=allow_internal)


def ensure_page(window, page_name: PageName):
    session = get_window_ui_session(window)
    if session is None:
        return None
    return session.page_host.ensure_page(page_name)


def get_loaded_page(window, page_name: PageName):
    session = get_window_ui_session(window)
    if session is None:
        return None
    return session.page_host.get_loaded_page(page_name)


def send_page_command(
    window,
    page_name: PageName,
    command: str,
    payload: dict | None = None,
    *,
    ensure: bool = True,
) -> bool:
    session = get_window_ui_session(window)
    if session is None:
        return False
    return session.page_host.send_page_command(
        page_name,
        command,
        payload,
        ensure=ensure,
    )


def get_current_page(window):
    session = get_window_ui_session(window)
    if session is None:
        return None
    return session.page_host.current_page()


def sync_titlebar_search_width(window) -> None:
    update_titlebar_search_width(window)


def refresh_titlebar_layout(window) -> None:
    """Обновляет верхнюю панель после первого показа окна."""
    sync_titlebar_search_width(window)

    title_bar = getattr(window, "titleBar", None)
    if title_bar is None:
        return

    layout = getattr(title_bar, "hBoxLayout", None)
    if layout is not None:
        try:
            layout.activate()
        except Exception:
            hidden_error()

    try:
        title_bar.updateGeometry()
    except Exception:
        hidden_error()
    try:
        title_bar.update()
    except Exception:
        hidden_error()


def persist_window_geometry(window) -> None:
    # Сворачивание в трей — обычное действие пользователя: снимок геометрии
    # берётся сразу, а запись в settings.sqlite3 делает фоновый поток.
    # Синхронная запись (force=True) нужна только при выходе из программы.
    window.window_geometry_runtime.persist_now()


def release_input_interaction_states(window) -> None:
    window.release_input_interaction_states()


def hide_window(window) -> None:
    window.hide()


def _refresh_window_after_show(window) -> None:
    try:
        from ui.theme_refresh import flush_pending_theme_refreshes

        flush_pending_theme_refreshes(window)
    except Exception:
        hidden_error()

    try:
        from ui.navigation.sidebar_builder import sync_nav_visibility

        sync_nav_visibility(window)
    except Exception:
        hidden_error()


def show_window(window) -> None:
    # Самый ранний сигнал возврата из трея: память подтягивается, пока строится показ.
    presence = getattr(window, "_window_presence", None)
    if presence is not None:
        try:
            presence.return_intent()
        except Exception:
            hidden_error()
    try:
        from ui.navigation.sidebar_builder import sync_existing_nav_visibility

        sync_existing_nav_visibility(window)
    except Exception:
        hidden_error()

    window.window_geometry_runtime.show_from_hidden()
    window.raise_()
    window.activateWindow()
    QTimer.singleShot(0, lambda current_window=window: _refresh_window_after_show(current_window))


def request_exit(window, *, stop_dpi: bool) -> None:
    window.request_exit(stop_dpi=bool(stop_dpi))


__all__ = [
    "ensure_page",
    "get_current_page",
    "get_loaded_page",
    "hide_window",
    "persist_window_geometry",
    "refresh_titlebar_layout",
    "release_input_interaction_states",
    "request_exit",
    "send_page_command",
    "show_page",
    "show_window",
    "sync_titlebar_search_width",
]
