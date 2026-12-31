from __future__ import annotations

import threading
import time as _time

from PyQt6.QtCore import QTimer

from config.runtime_layout import require_packaged_application
from log.log import log

from config.build_info import APP_VERSION

from main.qt_runtime import application_bootstrap
from main.runtime_state import (
    is_qt_event_diagnostic_enabled,
    log_startup_metric as emit_startup_metric,
)
from main.shell import shell_bootstrap
from utils.hidden_errors import hidden_error


QT_SCROLL_STYLE_AFTER_INTERACTIVE_MS = 2_000

# Остальные тяжёлые модули греются после готовности окна:
# main/post_startup_import_warmup.py.
IMPORT_WARMUP_MODULES = ("qtawesome",)
QT_AWESOME_WARMUP_TIMEOUT_SECONDS = 10.0
_qtawesome_warmup_finished = threading.Event()
_qtawesome_warmup_error: Exception | None = None


def warm_up_modules(names) -> tuple[str, ...]:
    """Импортирует модули по одному, не прерываясь на неудачном.

    Возвращает те, что удалось прогреть.
    """
    global _qtawesome_warmup_error
    warmed: list[str] = []
    for name in names:
        try:
            module = __import__(name)
            if name == "qtawesome":
                from main.qtawesome_font_policy import configure_qtawesome_module

                configure_qtawesome_module(module)
        except Exception as exc:
            if name == "qtawesome":
                _qtawesome_warmup_error = exc
            continue
        warmed.append(name)
    return tuple(warmed)


def _run_import_warmup() -> None:
    fonts = None
    try:
        warmed = warm_up_modules(IMPORT_WARMUP_MODULES)
        if "qtawesome" in warmed:
            fonts = _icon_fonts()
    finally:
        _qtawesome_warmup_finished.set()
    # Окно уже не ждёт: сами файлы шрифтов дочитываются рядом с его сборкой.
    if fonts is not None:
        fonts.read()


def _icon_fonts():
    """Шрифты значков читает этот поток, а не поток окна при первом значке."""
    try:
        import qtawesome

        from main.qtawesome_fonts import IconFonts

        return IconFonts(qtawesome, lambda text: log(text, "INFO"))
    except Exception as exc:
        log(f"Шрифты значков не подготовлены заранее: {exc}", "INFO")
        return None


def start_qtawesome_warmup() -> None:
    """Греет тяжёлые импорты в фоне после Qt bootstrap.

    Стартует после application_bootstrap(): к этому моменту тяжёлые импорты
    главного потока позади, дальше идёт конструктор окна (C++-код Qt, GIL
    свободен), и фоновый импорт успевает прогреться до сборки первой
    страницы, где qtawesome нужен.
    """
    global _qtawesome_warmup_error
    _qtawesome_warmup_error = None
    _qtawesome_warmup_finished.clear()

    threading.Thread(
        target=_run_import_warmup,
        daemon=True,
        name="import-warmup",
    ).start()


def wait_for_qtawesome_warmup(
    timeout: float = QT_AWESOME_WARMUP_TIMEOUT_SECONDS,
) -> None:
    """Не даёт окну запросить иконки до применения компактной политики."""
    if not _qtawesome_warmup_finished.wait(timeout=max(0.0, float(timeout))):
        raise RuntimeError("Фоновая подготовка qtawesome не завершилась вовремя")
    if _qtawesome_warmup_error is not None:
        raise RuntimeError("Не удалось применить политику шрифтов qtawesome") from (
            _qtawesome_warmup_error
        )


def _build_application_post_startup_deps(**kwargs):
    from main.application_post_startup import build_application_post_startup_deps

    return build_application_post_startup_deps(**kwargs)


def _install_post_startup_tasks(deps) -> None:
    from main.post_startup import install_post_startup_tasks

    install_post_startup_tasks(deps)


def _install_qt_scroll_style(app) -> None:
    try:
        from main.qt_runtime import _install_non_transient_scrollbars_style

        t_style = _time.perf_counter()
        replaced = _install_non_transient_scrollbars_style(app)
        emit_startup_metric(
            "StartupQtScrollStyle",
            f"{(_time.perf_counter() - t_style) * 1000:.0f}ms"
            f" | {'style replaced' if replaced else 'skipped: scrollbars already permanent'}",
        )
    except Exception:
        hidden_error()


def _install_qt_scroll_style_after_interactive(window, app) -> None:
    installed = False

    def _install_once(*_args) -> None:
        nonlocal installed
        if installed:
            return
        installed = True
        QTimer.singleShot(QT_SCROLL_STYLE_AFTER_INTERACTIVE_MS, lambda: _install_qt_scroll_style(app))

    try:
        if bool(window.startup_state.interactive_logged):
            _install_once()
            return
    except Exception:
        hidden_error()
        _install_once()
        return

    try:
        window.startup_interactive_ready.connect(_install_once)
    except Exception:
        hidden_error()
        _install_once()


def _install_post_startup_tasks_after_interactive(window, deps_or_factory) -> None:
    installed = False

    def _install_once(*_args) -> None:
        nonlocal installed
        if installed:
            return
        installed = True
        deps = deps_or_factory() if callable(deps_or_factory) else deps_or_factory
        QTimer.singleShot(0, lambda: _install_post_startup_tasks(deps))

    try:
        if bool(window.startup_state.interactive_logged):
            _install_once()
            return
    except Exception:
        hidden_error()
        _install_once()
        return

    try:
        window.startup_interactive_ready.connect(_install_once)
    except Exception:
        hidden_error()
        _install_once()


def _configure_window_appearance(window, appearance_actions) -> None:
    try:
        appearance_actions.start_premium_appearance()
    except Exception as exc:
        log(f"❌ Не удалось применить оформление окна: {exc}", "ERROR")

    try:
        from qfluentwidgets.common.config import qconfig
        from ui.theme import apply_window_background

        qconfig.themeChanged.connect(lambda _: apply_window_background(window))
    except Exception:
        hidden_error()

    try:
        from settings.appearance import peek_warmed_window_opacity

        opacity = peek_warmed_window_opacity()
        if opacity is not None and opacity != 100:
            appearance_actions.set_window_opacity(opacity)
    except Exception:
        hidden_error()

    try:
        from PyQt6.QtWidgets import QApplication
        from platforms import current as current_platform

        window.visual_state.windows_system_theme_watcher = current_platform().desktop.install_theme_watcher(
            QApplication.instance(),
            window,
        )
    except Exception:
        hidden_error()


def _finish_event_loop_bootstrap(*, app, window, application_controller, start_in_tray: bool) -> None:
    from main.windows_session_shutdown import connect_windows_session_shutdown

    t_total = _time.perf_counter()
    t_shutdown = _time.perf_counter()
    connect_windows_session_shutdown(app, window)
    emit_startup_metric(
        "StartupLateBootstrapShutdownHook",
        f"{(_time.perf_counter() - t_shutdown) * 1000:.0f}ms",
    )
    t_appearance = _time.perf_counter()
    _configure_window_appearance(window, application_controller.window_state_actions)
    emit_startup_metric(
        "StartupLateBootstrapAppearance",
        f"{(_time.perf_counter() - t_appearance) * 1000:.0f}ms",
    )

    t_bridge = _time.perf_counter()
    from startup.show_window_bridge import ShowWindowBridge

    bridge = ShowWindowBridge(window)
    bridge.start()
    # Ссылка удерживается на окне: локальная переменная была бы собрана GC,
    # и сигнал показа окна перестал бы доставляться.
    window._show_window_bridge = bridge
    emit_startup_metric(
        "StartupLateBootstrapShowBridge",
        f"{(_time.perf_counter() - t_bridge) * 1000:.0f}ms",
    )

    # Дверь для команд снаружи (zapret-cli, агенты, проверки): те же команды, что у кнопок.
    # Ссылка держится на окне, как и мост выше.
    from cli.assembly import start_command_server

    t_commands = _time.perf_counter()
    window._command_server = start_command_server(application_controller.app_runtime.commands)
    emit_startup_metric(
        "StartupLateBootstrapCommands",
        f"{(_time.perf_counter() - t_commands) * 1000:.0f}ms",
    )

    # Присутствие окна: приоритет над фоновыми потоками, пока окно на экране,
    # и подготовка памяти к возврату из фона (ui.window_presence). Ссылка
    # держится на окне, как и мост выше.
    from ui.window_presence import install_window_presence

    window._window_presence = install_window_presence(window)

    if start_in_tray:
        log("Запуск приложения скрыто в трее", "TRAY")

    t_deferred = _time.perf_counter()
    _install_qt_scroll_style_after_interactive(window, app)
    _install_post_startup_tasks_after_interactive(
        window,
        lambda: _build_application_post_startup_deps(
            window=window,
            app_runtime=application_controller.app_runtime,
        ),
    )
    emit_startup_metric(
        "StartupLateBootstrapDeferredHooks",
        f"{(_time.perf_counter() - t_deferred) * 1000:.0f}ms",
    )
    emit_startup_metric(
        "StartupLateBootstrapTotal",
        f"{(_time.perf_counter() - t_total) * 1000:.0f}ms",
    )


def main() -> None:
    # Это вторая, внутренняя граница запуска. Верхний src/main.py проверяет
    # её до импортов приложения, а здесь запрещаем обход через прямой вызов
    # main.entry.main() из обычного Python.
    require_packaged_application()

    log("=== ЗАПУСК ПРИЛОЖЕНИЯ ===", "🔹 main")
    log(APP_VERSION, "🔹 main")

    try:
        from main.process_start_time import exe_to_python_ms

        exe_gap_ms = exe_to_python_ms()
        if exe_gap_ms is not None:
            emit_startup_metric("StartupExeToPython", f"{exe_gap_ms}ms")
    except Exception:
        hidden_error()

    try:
        # Установка с XDG-папками (Linux): создать папки пользователя и заполнить встроенные пресеты.
        from config.runtime_layout import APPLICATION_PATHS
        from config.xdg_seed import seed_user_data

        seed_user_data(APPLICATION_PATHS)
    except Exception as exc:
        log(f"Не удалось подготовить папки данных пользователя: {exc}", "WARNING")

    try:
        t_settings = _time.perf_counter()
        from settings.store import prepare_settings_database

        prepare_settings_database()
        emit_startup_metric(
            "StartupSettingsDatabase",
            f"{(_time.perf_counter() - t_settings) * 1000:.0f}ms",
        )
    except Exception as exc:
        log(f"Не удалось подготовить settings.sqlite3: {exc}", "WARNING")

    t_shell = _time.perf_counter()
    start_in_tray = shell_bootstrap()
    emit_startup_metric(
        "StartupShellBootstrap",
        f"{(_time.perf_counter() - t_shell) * 1000:.0f}ms",
    )
    t_app = _time.perf_counter()
    app = application_bootstrap()
    emit_startup_metric(
        "StartupApplicationBootstrap",
        f"{(_time.perf_counter() - t_app) * 1000:.0f}ms",
    )
    start_qtawesome_warmup()
    if is_qt_event_diagnostic_enabled():
        try:
            from main.qt_event_diagnostics import install_qt_event_diagnostic

            install_qt_event_diagnostic(app)
        except Exception as exc:
            log(f"Не удалось включить Qt event diagnostic: {exc}", "WARNING")

    t_controller_import = _time.perf_counter()
    from main.application_controller import ApplicationController
    emit_startup_metric(
        "StartupApplicationControllerImport",
        f"{(_time.perf_counter() - t_controller_import) * 1000:.0f}ms",
    )
    t_qtawesome = _time.perf_counter()
    wait_for_qtawesome_warmup()
    emit_startup_metric(
        "StartupQtAwesomePolicyReady",
        f"{(_time.perf_counter() - t_qtawesome) * 1000:.0f}ms",
    )
    t_window_import = _time.perf_counter()
    from main.window import LupiDPIApp
    emit_startup_metric(
        "StartupWindowClassImport",
        f"{(_time.perf_counter() - t_window_import) * 1000:.0f}ms",
    )

    t_controller_init = _time.perf_counter()
    application_controller = ApplicationController(
        window_cls=LupiDPIApp,
        start_in_tray=start_in_tray,
    )
    emit_startup_metric(
        "StartupApplicationControllerInit",
        f"{(_time.perf_counter() - t_controller_init) * 1000:.0f}ms",
    )
    window = application_controller.create_window()
    QTimer.singleShot(
        0,
        lambda: _finish_event_loop_bootstrap(
            app=app,
            window=window,
            application_controller=application_controller,
            start_in_tray=bool(start_in_tray),
        ),
    )
    # Наблюдатель за отзывчивостью интерфейса живёт ровно столько, сколько
    # крутится event loop: блокировки GUI-потока попадают в лог со стеком.
    from core.runtime.presence import window_shown
    from ui.ui_freeze_watchdog import install_ui_freeze_watchdog

    install_ui_freeze_watchdog(window_shown)
    from main.interrupt_signals import install_interrupt_handlers
    from main.process_exit import finish_process

    install_interrupt_handlers(
        app,
        ask_exit=lambda: window.request_exit(stop_dpi=False, farewell=False),
        force_exit=finish_process,
    )
    exit_code = app.exec()
    # Обычный sys.exit() здесь ронял процесс с нарушением доступа: уборка
    # PyQt при завершении интерпретатора ломалась об обработчики программы.
    # Как выход устроен теперь и почему — в main/process_exit.py.
    from main.process_exit import finish_process

    finish_process(exit_code)
