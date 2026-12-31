from __future__ import annotations

import os
import sys
import time as _time

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from main.runtime_state import log_startup_metric as emit_startup_metric
from utils.hidden_errors import hidden_error


_QT_RUNTIME_READY = False


def _apply_application_icon(app: QApplication) -> str:
    """Один раз задаёт общий значок до создания главного окна."""
    from PyQt6.QtGui import QIcon

    from app.app_icon_resources import resolve_existing_app_icon_path

    icon_path = resolve_existing_app_icon_path()
    if not icon_path:
        return ""

    icon = QIcon(icon_path)
    if icon.isNull():
        return ""

    app.setWindowIcon(icon)
    return icon_path


def apply_gui_gil_switch_interval() -> None:
    """Окно получает замок Python за 2 мс, а ждущие потоки спят, а не крутятся.

    Замеры и причина именно такого числа — в ui.gui_thread_priority. Включается сразу, ещё до окна: на запуск
    приходится больше всего фоновой работы; дальше интервалом управляет
    видимость окна.
    """
    from ui.gui_thread_priority import set_gui_gil_priority

    set_gui_gil_priority(True)
    from ui.python_lock_crowd import start_crowd_guard

    start_crowd_guard()


def preload_darkdetect_without_wmi() -> None:
    """Загружает darkdetect, не давая ему спросить версию Windows через WMI.

    Библиотека (её тянет qfluentwidgets) при импорте вызывает
    platform.release() и platform.version(). На Windows это запрос к WMI:
    ~50 мс на быстром компьютере до появления окна. Ей нужно только «Windows
    не ниже 10 и сборка не ниже 14393», а это мгновенно отвечает
    sys.getwindowsversion().
    """
    if sys.platform != "win32":
        return
    try:
        version = sys.getwindowsversion()
    except AttributeError:
        return
    import platform

    original_release, original_version = platform.release, platform.version
    platform.release = lambda: str(version.major)
    platform.version = lambda: f"{version.major}.{version.minor}.{version.build}"
    try:
        import darkdetect  # noqa: F401
    except Exception:
        hidden_error()
    finally:
        platform.release, platform.version = original_release, original_version


def skip_frameless_wmi_version_probe() -> None:
    """Отвечает библиотеке окна «это не Windows 7» без похода в WMI.

    qframelesswindow в конструкторе окна вызывает isWin7(), а та —
    platform.platform(). На Windows эта функция спрашивает WMI: ~75 мс на
    быстром компьютере и заметно больше на медленном, и всё это до появления
    окна. Ниже Windows 10 1809 программа не запускается вовсе
    (platforms.windows.system_support), поэтому ответ известен заранее.
    """
    try:
        from qframelesswindow.utils import win32_utils
    except Exception:
        hidden_error()
        return
    win32_utils.isWin7 = lambda: False
    _tolerate_a_dead_window_handle(win32_utils)
    _maximize_through_qt_when_windows_refuses(win32_utils)
    from platforms import current as current_platform

    current_platform().desktop.answer_for_taskbar(win32_utils)


def _maximize_through_qt_when_windows_refuses(win32_utils) -> None:
    """Кнопка «развернуть» и двойной щелчок по заголовку работают и тогда, когда Windows не знает окна с этим номером.

    Отчёты 22.0.1.107 и 22.0.1.126: библиотека шлёт команду окну по номеру, Windows отвечает «недопустимый дескриптор окна»
    (1400) на каждый щелчок, и человек не может развернуть окно. Сам Qt свой настоящий номер знает.
    """
    move_resize = getattr(win32_utils, "WindowsMoveResize", None)
    original = getattr(move_resize, "toggleMaxState", None)
    if not callable(original):
        return
    told = []

    def toggle(window) -> None:
        maximized = window.isMaximized()
        try:
            original(window)
        except Exception as exc:
            if not told:
                from log.log import log

                told.append(True)
                handle = window.windowHandle()
                log(f"Windows не приняла команду развернуть окно ({exc}), её выполнил Qt: номер окна у программы "
                    f"{int(window.winId())}, у Qt {int(handle.winId()) if handle is not None else 'нет'}", "INFO")
            if maximized:
                window.showNormal()
            else:
                window.showMaximized()

    move_resize.toggleMaxState = staticmethod(toggle)


def _tolerate_a_dead_window_handle(win32_utils) -> None:
    """«Развёрнуто ли окно» у окна, которое Windows уже закрыла, — это «нет», а не ошибка.

    Отчёт 22.0.1.98: программу вызвали из трея, Qt менял окно Windows под своим окном, и вопрос библиотеки
    пришёлся на старое («GetWindowPlacement: недопустимый дескриптор окна»). Ошибка обрывала обработку события
    и показывалась человеку.
    """
    original = getattr(win32_utils, "isMaximized", None)
    if original is None:
        return

    def is_maximized(hwnd) -> bool:
        try:
            return original(hwnd)
        except Exception as exc:
            from log.log import log

            log(f"Windows не ответила, развёрнуто ли окно ({exc}): считаем, что нет", "DEBUG")
            return False

    win32_utils.isMaximized = is_maximized


def apply_high_dpi_policy() -> bool:
    """Закрепляет дробное масштабирование экрана до создания QApplication.

    В Qt 6 масштаб экрана включён всегда, а старые Qt 5-атрибуты
    (AA_EnableHighDpiScaling, AA_UseHighDpiPixmaps) и переменная
    QT_AUTO_SCREEN_SCALE_FACTOR ничего не делают. Остаётся одно решение:
    как округлять масштаб. «PassThrough» берёт его как есть (125 %, 150 %),
    а «Round» округлил бы до 100 или 200 % и сделал бы окно мелким или
    огромным. Правило задаётся только до создания QApplication, поэтому, если
    приложение уже есть, функция ничего не меняет и возвращает False.
    """
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "1"
    # Переменная окружения пользователя не должна сбивать округление.
    os.environ["QT_SCALE_FACTOR_ROUNDING_POLICY"] = "PassThrough"
    from PyQt6.QtGui import QGuiApplication

    if QGuiApplication.instance() is not None:
        return False
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    return True


def apply_text_antialiasing(app: QApplication) -> bool:
    """Просит у системы сглаженный текст для шрифта приложения по умолчанию.

    Без этого Qt идёт за настройкой Windows «сглаживать шрифты»: если её
    выключили, весь текст рисуется ступеньками. Стратегия PreferAntialias
    просит сглаживание всегда, где шрифт его умеет. Рисунки (круги, скруглённые
    рамки, значки) сглаживает сам код каждого виджета через setRenderHint.
    Возвращает True, если шрифт был изменён.
    """
    from PyQt6.QtGui import QFont

    font = app.font()
    if font.styleStrategy() == QFont.StyleStrategy.PreferAntialias:
        return False
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)
    return True


def _install_animation_py314_compat() -> None:
    if sys.version_info < (3, 14):
        return
    try:
        from PyQt6.QtCore import (
            QAbstractAnimation,
            QVariantAnimation,
            QPropertyAnimation,
            QSequentialAnimationGroup,
            QParallelAnimationGroup,
        )
    except ImportError:
        return
    try:
        _c_start = QAbstractAnimation.start
        _c_stop = QAbstractAnimation.stop
        _c_pause = QAbstractAnimation.pause
        _c_resume = QAbstractAnimation.resume
    except AttributeError:
        return

    deletion_policy = QAbstractAnimation.DeletionPolicy

    def _start(self, policy: deletion_policy = deletion_policy.KeepWhenStopped) -> None:
        _c_start(self, policy)

    def _stop(self) -> None:
        _c_stop(self)

    def _pause(self) -> None:
        _c_pause(self)

    def _resume(self) -> None:
        _c_resume(self)

    patches = {"start": _start, "stop": _stop, "pause": _pause, "resume": _resume}
    classes = (
        QAbstractAnimation,
        QVariantAnimation,
        QPropertyAnimation,
        QSequentialAnimationGroup,
        QParallelAnimationGroup,
    )
    for cls in classes:
        for attr_name, fn in patches.items():
            try:
                if hasattr(cls, attr_name):
                    setattr(cls, attr_name, fn)
            except Exception:
                hidden_error()


def _connect_qfluent_accent_signal_lazy() -> None:
    """Подписывает сброс кэша темы без раннего импорта всего ui.theme."""
    try:
        from qfluentwidgets.common.config import qconfig

        def _invalidate_theme_cache(_color) -> None:
            try:
                from ui.theme import invalidate_theme_tokens_cache

                invalidate_theme_tokens_cache()
            except Exception:
                hidden_error()

        qconfig.themeColorChanged.connect(_invalidate_theme_cache)
    except Exception:
        hidden_error()


def ensure_qt_runtime() -> QApplication:
    global _QT_RUNTIME_READY

    os.environ["QT_API"] = "pyqt6"
    apply_gui_gil_switch_interval()
    apply_high_dpi_policy()

    t_qapp = _time.perf_counter()
    app = QApplication.instance() or QApplication(sys.argv)
    from main.gui_garbage import install_gui_garbage_collector

    install_gui_garbage_collector(app)
    apply_text_antialiasing(app)
    emit_startup_metric(
        "StartupQtRuntimeQApplication",
        f"{(_time.perf_counter() - t_qapp) * 1000:.0f}ms",
    )

    # Дальше по коду фоновые точки входа сверяются с этим потоком: работа,
    # уехавшая в GUI-поток, обязана быть видна в логе, а не только по
    # зависшему окну.
    from core.background.ui_thread_guard import mark_gui_thread

    mark_gui_thread()

    if _QT_RUNTIME_READY:
        return app

    from platforms import current as current_platform

    current_platform().desktop.prepare_first_window()
    t_hooks = _time.perf_counter()
    preload_darkdetect_without_wmi()
    t_fluent_translator = _time.perf_counter()
    from ui.fluent_translator import install_fluent_translator

    install_fluent_translator(app)
    emit_startup_metric(
        "StartupQtFluentTranslator",
        f"{(_time.perf_counter() - t_fluent_translator) * 1000:.0f}ms",
    )
    skip_frameless_wmi_version_probe()
    t_infobar_duration = _time.perf_counter()
    from ui.infobar_duration import install_infobar_min_duration

    install_infobar_min_duration()
    emit_startup_metric(
        "StartupQtInfoBarDuration",
        f"{(_time.perf_counter() - t_infobar_duration) * 1000:.0f}ms",
    )
    t_infobar_layout = _time.perf_counter()
    from ui.infobar_layout import install_infobar_adaptive_layout

    install_infobar_adaptive_layout()
    emit_startup_metric(
        "StartupQtInfoBarLayout",
        f"{(_time.perf_counter() - t_infobar_layout) * 1000:.0f}ms",
    )
    from ui.infobar_dead_guard import install_infobar_dead_bar_guard

    install_infobar_dead_bar_guard()
    # Последним из перехватчиков InfoBar.new: проверка потока должна сработать
    # раньше кода, который читает размеры окна-родителя.
    from ui.infobar_thread_guard import install_infobar_window_thread_guard

    install_infobar_window_thread_guard()
    t_combo_guard = _time.perf_counter()
    from ui.combo_popup_guard import install_global_combo_popup_closer

    install_global_combo_popup_closer(app)
    emit_startup_metric(
        "StartupQtComboPopupGuard",
        f"{(_time.perf_counter() - t_combo_guard) * 1000:.0f}ms",
    )
    t_tooltip_guard = _time.perf_counter()
    from ui.native_tooltip_guard import install_native_tooltip_guard

    install_native_tooltip_guard(app)
    emit_startup_metric(
        "StartupQtNativeToolTipGuard",
        f"{(_time.perf_counter() - t_tooltip_guard) * 1000:.0f}ms",
    )
    t_animation = _time.perf_counter()
    _install_animation_py314_compat()
    emit_startup_metric(
        "StartupQtAnimationCompat",
        f"{(_time.perf_counter() - t_animation) * 1000:.0f}ms",
    )
    t_signal_guards = _time.perf_counter()
    from ui.qfluent_signal_guards import install_qfluent_theme_signal_guards

    install_qfluent_theme_signal_guards()
    emit_startup_metric(
        "StartupQtThemeSignalGuards",
        f"{(_time.perf_counter() - t_signal_guards) * 1000:.0f}ms",
    )
    t_icon_cache = _time.perf_counter()
    from ui.qfluent_icon_cache import install_qfluent_icon_cache

    install_qfluent_icon_cache(app)
    emit_startup_metric(
        "StartupQtFluentIconCache",
        f"{(_time.perf_counter() - t_icon_cache) * 1000:.0f}ms",
    )
    t_style_cache = _time.perf_counter()
    from ui.qfluent_style_cache import install_qfluent_style_cache

    install_qfluent_style_cache()
    from ui.kept_styles import keep_library_styles

    keep_library_styles()
    emit_startup_metric(
        "StartupQtFluentStyleCache",
        f"{(_time.perf_counter() - t_style_cache) * 1000:.0f}ms",
    )
    t_button_motion = _time.perf_counter()
    from ui.button_motion import install_button_motion

    install_button_motion()
    emit_startup_metric(
        "StartupQtButtonMotion",
        f"{(_time.perf_counter() - t_button_motion) * 1000:.0f}ms",
    )
    t_accent_signal = _time.perf_counter()
    _connect_qfluent_accent_signal_lazy()
    emit_startup_metric(
        "StartupQtAccentSignal",
        f"{(_time.perf_counter() - t_accent_signal) * 1000:.0f}ms",
    )
    emit_startup_metric(
        "StartupQtRuntimeReadyHooks",
        f"{(_time.perf_counter() - t_hooks) * 1000:.0f}ms",
    )

    _QT_RUNTIME_READY = True
    return app


def _install_non_transient_scrollbars_style(app: QApplication) -> bool:
    """Отключает исчезающие скроллбары, если текущий стиль их включает.

    `setStyle` заново полирует каждый живой виджет и блокирует GUI-поток на
    сотни миллисекунд (в логах старта — ~630 мс). Штатные стили Windows и
    Fusion и без подмены сообщают `SH_ScrollBar_Transient = 0`, поэтому сначала
    спрашиваем стиль и подменяем его, только когда это действительно меняет
    поведение. Возвращает True, если подмена состоялась.
    """
    from PyQt6.QtWidgets import QProxyStyle, QStyle

    current_style = app.style()
    if current_style is not None and not current_style.styleHint(
        QStyle.StyleHint.SH_ScrollBar_Transient
    ):
        return False

    class _NoTransientScrollbarsStyle(QProxyStyle):
        def styleHint(self, hint, option=None, widget=None, returnData=None):
            if hint == QStyle.StyleHint.SH_ScrollBar_Transient:
                return 0
            return super().styleHint(hint, option, widget, returnData)

    app.setStyle(_NoTransientScrollbarsStyle(current_style))
    return True


def application_bootstrap() -> QApplication:
    t_runtime = _time.perf_counter()
    app = ensure_qt_runtime()
    emit_startup_metric(
        "StartupQtRuntimeEnsure",
        f"{(_time.perf_counter() - t_runtime) * 1000:.0f}ms",
    )

    t_icon = _time.perf_counter()
    _apply_application_icon(app)
    emit_startup_metric(
        "StartupQtApplicationIcon",
        f"{(_time.perf_counter() - t_icon) * 1000:.0f}ms",
    )
    try:
        app.setQuitOnLastWindowClosed(False)

        from log.crash_handler import install_qt_crash_handler

        t_crash = _time.perf_counter()
        install_qt_crash_handler(app)
        emit_startup_metric(
            "StartupQtCrashHandler",
            f"{(_time.perf_counter() - t_crash) * 1000:.0f}ms",
        )
    except Exception as exc:
        from platforms import MessageKind, current as current_platform

        current_platform().messages.show("Zapret", f"Ошибка инициализации Qt: {exc}", MessageKind.ERROR)

    t_theme = _time.perf_counter()
    from qfluentwidgets import Theme, setTheme
    from qfluentwidgets.common.config import qconfig
    from PyQt6.QtGui import QColor

    try:
        from settings.appearance import load_display_mode

        display_mode = load_display_mode()
    except Exception:
        hidden_error()
        display_mode = "dark"

    if display_mode == "light":
        setTheme(Theme.LIGHT)
    elif display_mode == "system":
        setTheme(Theme.AUTO)
    else:
        setTheme(Theme.DARK)
    emit_startup_metric(
        "StartupQtThemeMode",
        f"{(_time.perf_counter() - t_theme) * 1000:.0f}ms",
    )

    t_round_menu_hairline = _time.perf_counter()
    try:
        from ui.popup_menu_style import install_global_round_menu_hairline_fix

        install_global_round_menu_hairline_fix(app)
    except Exception:
        hidden_error()
    emit_startup_metric(
        "StartupQtRoundMenuHairlineFix",
        f"{(_time.perf_counter() - t_round_menu_hairline) * 1000:.0f}ms",
    )

    t_smooth_scroll_policy = _time.perf_counter()
    try:
        from ui.smooth_scroll import install_global_smooth_scroll_policy

        install_global_smooth_scroll_policy()
    except Exception:
        hidden_error()
    emit_startup_metric(
        "StartupQtSmoothScrollPolicy",
        f"{(_time.perf_counter() - t_smooth_scroll_policy) * 1000:.0f}ms",
    )

    t_accent = _time.perf_counter()
    try:
        from settings.appearance import load_accent_color

        accent_hex = load_accent_color().hex_color
        if accent_hex:
            color = QColor(accent_hex)
            if color.isValid():
                qconfig.set(qconfig.themeColor, color)
    except Exception:
        hidden_error()
    emit_startup_metric(
        "StartupQtAccent",
        f"{(_time.perf_counter() - t_accent) * 1000:.0f}ms",
    )

    return app
