"""Подписки главного окна на общий UI-store.

Архитектурная проверка разрешает окну подписываться на store только отсюда
(app/architecture_checks.py: check_no_window_level_state_subscriptions).
"""

from __future__ import annotations

from PyQt6 import sip
from PyQt6.QtCore import QTimer

from app.page_names import PageName
from donater.premium_display import premium_display_from_ui_state
from winws_runtime.launch_control import launch_phase_from_state
from ui.launch_title_badge import LaunchTitleBadge
from ui.navigation.text_sync import resolve_ui_language
from ui.subscription_title_badge import SubscriptionTitleBadge
from ui.version_title_badge import VersionTitleBadge, title_without_version
from ui.window_adapter import show_page, sync_titlebar_search_width
from ui.window_ui_session import get_window_ui_session
from utils.hidden_errors import hidden_error


SUBSCRIPTION_BADGE_FIELDS = frozenset(
    {
        "subscription_known",
        "subscription_is_premium",
        "subscription_days_remaining",
    }
)


def _window_language(window) -> str:
    session = get_window_ui_session(window)
    if session is not None:
        return session.ui_language
    return resolve_ui_language(window)


def _subscription_badge_insert_index(window, layout) -> int:
    version_badge = window.titleBar.findChild(VersionTitleBadge)
    if version_badge is not None:
        version_index = layout.indexOf(version_badge)
        if version_index >= 0:
            return version_index + 1
    title_label = getattr(window.titleBar, "titleLabel", None)
    if title_label is not None:
        title_index = layout.indexOf(title_label)
        if title_index >= 0:
            return title_index + 1

    session = get_window_ui_session(window)
    search_widget = None if session is None else session.sidebar_search_nav_widget
    if search_widget is not None:
        search_index = layout.indexOf(search_widget)
        if search_index >= 0:
            return search_index

    return max(0, layout.count() - 1)


def open_updates_and_check(window) -> None:
    """Клик по плашке версии: страница «Обновления» и проверка обновления, как кнопка «Проверить» на ней."""
    from ui.window_adapter import get_loaded_page

    show_page(window, PageName.SERVERS)
    page = get_loaded_page(window, PageName.SERVERS)
    check_now = getattr(page, "check_now", None)
    if callable(check_now):
        check_now()


def bind_version_title_badge(window, version: str) -> VersionTitleBadge | None:
    """Плашка версии сразу после названия окна; название в панели — без версии."""
    title_bar = getattr(window, "titleBar", None)
    layout = getattr(title_bar, "hBoxLayout", None)
    title_label = getattr(title_bar, "titleLabel", None)
    if title_bar is None or layout is None or title_label is None:
        return None
    existing = title_bar.findChild(VersionTitleBadge)
    if existing is not None:
        return existing

    def _strip_version(*_args) -> None:
        if sip.isdeleted(title_label):
            return
        text = title_without_version(title_label.text())
        if text != title_label.text():
            title_label.setText(text)
            title_label.adjustSize()

    _strip_version()
    # панель заново ставит заголовок окна при каждом его изменении: этот обработчик подключён позже и идёт следом
    window.windowTitleChanged.connect(_strip_version)

    badge = VersionTitleBadge(version, title_bar, language_provider=lambda: _window_language(window))
    index = layout.indexOf(title_label)
    layout.insertSpacing(index + 1, TITLE_BADGE_GAP)
    layout.insertWidget(index + 2, badge)
    badge.clicked.connect(lambda _checked=False: open_updates_and_check(window))
    return badge


def bind_subscription_title_badge(window, ui_state_store) -> SubscriptionTitleBadge | None:
    """Ставит метку FREE/PREMIUM после названия окна и подписывает её на store."""
    title_bar = getattr(window, "titleBar", None)
    layout = getattr(title_bar, "hBoxLayout", None)
    if title_bar is None or layout is None:
        return None

    existing = title_bar.findChild(SubscriptionTitleBadge)
    if existing is not None:
        return existing

    badge = SubscriptionTitleBadge(title_bar, language_provider=lambda: _window_language(window))
    index = _subscription_badge_insert_index(window, layout)
    if title_bar.findChild(VersionTitleBadge) is not None:
        # промежуток между «v22.0.1.66» и «FREE», чтобы значки не слипались (владелец 2026-12-21)
        layout.insertSpacing(index, TITLE_BADGE_GAP)
        index += 1
    layout.insertWidget(index, badge)
    badge.clicked.connect(lambda: show_page(window, PageName.PREMIUM))

    def _sync_search_width() -> None:
        if not sip.isdeleted(window):
            sync_titlebar_search_width(window)

    def _on_ui_state_changed(state, _changed_fields: frozenset[str]) -> None:
        if sip.isdeleted(badge):
            return
        if badge.set_display(premium_display_from_ui_state(state)):
            # Поиск в titleBar центрируется по ширине соседей; новая ширина
            # метки становится известна только после применения layout.
            QTimer.singleShot(0, _sync_search_width)

    unsubscribe = ui_state_store.subscribe(
        _on_ui_state_changed,
        fields=SUBSCRIPTION_BADGE_FIELDS,
        emit_initial=True,
    )

    def _unsubscribe_on_destroy(*_args) -> None:
        # При закрытии приложения store может быть уже разобран раньше метки.
        try:
            unsubscribe()
        except Exception:
            hidden_error()

    badge.destroyed.connect(_unsubscribe_on_destroy)
    return badge


def retranslate_version_title_badge(window) -> None:
    title_bar = getattr(window, "titleBar", None)
    badge = None if title_bar is None else title_bar.findChild(VersionTitleBadge)
    if badge is not None:
        badge.retranslate()


def retranslate_subscription_title_badge(window) -> None:
    title_bar = getattr(window, "titleBar", None)
    if title_bar is None:
        return
    badge = title_bar.findChild(SubscriptionTitleBadge)
    if badge is not None and badge.retranslate():
        sync_titlebar_search_width(window)


PREMIUM_APPEARANCE_FIELDS = frozenset({"subscription_known", "subscription_is_premium"})


def bind_premium_appearance(premium_appearance, ui_state_store):
    """Подписывает применение Premium-оформления окна на статус подписки.

    Сразу применяет текущее состояние и возвращает функцию отписки.
    """
    return ui_state_store.subscribe(
        premium_appearance.on_subscription_changed,
        fields=PREMIUM_APPEARANCE_FIELDS,
        emit_initial=True,
    )


LAUNCH_BADGE_FIELDS = frozenset(
    {
        "launch_phase",
        "launch_running",
        "launch_method",
    }
)


# Промежуток между значками подписки и состояния Zapret в заголовке окна.
TITLE_BADGE_GAP = 10


def _launch_badge_insert_index(window, layout) -> int:
    subscription_badge = window.titleBar.findChild(SubscriptionTitleBadge)
    if subscription_badge is not None:
        badge_index = layout.indexOf(subscription_badge)
        if badge_index >= 0:
            return badge_index + 1
    return _subscription_badge_insert_index(window, layout)


def bind_launch_title_badge(window, ui_state_store, launch_control) -> LaunchTitleBadge | None:
    """Ставит метку состояния Zapret после метки подписки: видна в любом разделе."""
    title_bar = getattr(window, "titleBar", None)
    layout = getattr(title_bar, "hBoxLayout", None)
    if title_bar is None or layout is None or launch_control is None:
        return None

    existing = title_bar.findChild(LaunchTitleBadge)
    if existing is not None:
        return existing

    badge = LaunchTitleBadge(title_bar, language_provider=lambda: _window_language(window))
    index = _launch_badge_insert_index(window, layout)
    if title_bar.findChild(SubscriptionTitleBadge) is not None:
        # Промежуток между «PREMIUM» и «Работает», чтобы значки не слипались.
        layout.insertSpacing(index, TITLE_BADGE_GAP)
        index += 1
    layout.insertWidget(index, badge)
    badge.clicked.connect(lambda _checked=False: launch_control.toggle())

    def _sync_search_width() -> None:
        if not sip.isdeleted(window):
            sync_titlebar_search_width(window)

    def _on_ui_state_changed(state, _changed_fields: frozenset[str]) -> None:
        if sip.isdeleted(badge):
            return
        changed = badge.set_state(
            phase=launch_phase_from_state(state),
            launch_method=str(getattr(state, "launch_method", "") or ""),
        )
        if changed:
            QTimer.singleShot(0, _sync_search_width)

    unsubscribe = ui_state_store.subscribe(
        _on_ui_state_changed,
        fields=LAUNCH_BADGE_FIELDS,
        emit_initial=True,
    )

    def _unsubscribe_on_destroy(*_args) -> None:
        try:
            unsubscribe()
        except Exception:
            hidden_error()

    badge.destroyed.connect(_unsubscribe_on_destroy)
    return badge


def retranslate_launch_title_badge(window) -> None:
    title_bar = getattr(window, "titleBar", None)
    if title_bar is None:
        return
    badge = title_bar.findChild(LaunchTitleBadge)
    if badge is not None and badge.retranslate():
        sync_titlebar_search_width(window)


def follow_launch_method(window, ui_state_store, *, after_launch_method_changed) -> None:
    """Окно идёт за режимом работы, кто бы его ни сменил: страница «Режим» или zapret-cli."""
    from PyQt6.QtCore import QTimer

    from app.page_names import PageName
    from settings.dpi.launch_method import get_current_launch_method

    shown = get_current_launch_method(default="")

    def _follow() -> None:
        nonlocal shown
        method = get_current_launch_method(default=shown)
        if method == shown:
            return
        shown = method
        from ui.window_adapter import send_page_command

        after_launch_method_changed(method)
        send_page_command(window, PageName.DPI_SETTINGS, "launch_method_changed", {}, ensure=False)

    # Счётчик растёт до переключения движка и после него: окно меняется, когда ядро закончило.
    ui_state_store.subscribe(lambda _state, _changed: QTimer.singleShot(0, _follow), fields={"mode_revision"})


def bind_window_ui_state(window, ui_state_store, *, launch_control=None) -> None:
    """Все подписки окна на store: метки подписки и состояния Zapret в titleBar (и плашка версии перед ними)."""
    from config.build_info import APP_VERSION

    bind_version_title_badge(window, APP_VERSION)
    bind_subscription_title_badge(window, ui_state_store)
    bind_launch_title_badge(window, ui_state_store, launch_control)


__all__ = [
    "LAUNCH_BADGE_FIELDS",
    "PREMIUM_APPEARANCE_FIELDS",
    "SUBSCRIPTION_BADGE_FIELDS",
    "bind_launch_title_badge",
    "bind_premium_appearance",
    "bind_subscription_title_badge",
    "bind_version_title_badge",
    "open_updates_and_check",
    "bind_window_ui_state",
    "retranslate_launch_title_badge",
    "retranslate_subscription_title_badge",
    "retranslate_version_title_badge",
]
