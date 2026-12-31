# ui/fluent_app_window.py
"""
Main app window using qfluentwidgets FluentWindow (WinUI 3 style).
Replaces the old QWidget + FramelessWindowMixin + CustomTitleBar stack.
"""
import time as _time
from qfluentwidgets import (
    FluentWindow, NavigationItemPosition, FluentIcon,
    setTheme, Theme, setThemeColor, NavigationAvatarWidget,
)
from qfluentwidgets import NavigationWidget
from PyQt6.QtWidgets import QApplication, QWidget, QLabel
from PyQt6.QtGui import QPixmap, QPainter, QColor
from PyQt6.QtCore import QAbstractAnimation, QEvent, QSize, Qt

from config.build_info import APP_VERSION

from log.log import log
from main.runtime_state import log_startup_metric as emit_startup_metric
from ui.widgets.spinning_logo import SpinningLogo
from ui.window_preset_file_drop import WindowPresetFileDropFilter
from platforms import current as current_platform
from utils.hidden_errors import hidden_error


# Логотип рисуется на 18 px, как стандартный значок qfluentwidgets; коробка
# чуть больше, чтобы края логотипа не обрезались при повороте.
TITLEBAR_LOGO_BOX_SIZE = 20


class ZapretFluentWindow(FluentWindow):
    """Main app window using qfluentwidgets FluentWindow (WinUI 3 style)."""

    def __init__(self, parent=None):
        # Tint color painted as window background (below all content, above Mica).
        # QColor(0,0,0,0) = pure Mica (no tint), alpha 1-200 = visible tint.
        self._mica_tint_color = QColor(0, 0, 0, 0)

        t_super = _time.perf_counter()
        super().__init__(parent)
        emit_startup_metric(
            "StartupFluentWindowSuper",
            f"{(_time.perf_counter() - t_super) * 1000:.0f}ms",
        )
        self.setWindowTitle(f"Zapret2 v{APP_VERSION}")
        # Стандартный «выезд» страниц снизу отключён: при открытии страницы
        # её карточки выплывают по очереди (ui/widgets/stagger_float_in.py,
        # подключается в BasePage).
        self.stackedWidget.setAnimationEnabled(False)
        self._sync_titlebar_icon_from_application()
        self._install_preset_file_drop_filter()

        # Theme mode (DARK/LIGHT) is set in main.py via _sync_theme_mode_to_qfluent()
        # before the window is created, so no hardcoded setTheme(DARK) here.

    def setTitleBar(self, title_bar) -> None:  # noqa: N802 (qfluentwidgets API)
        """Безопасно заменяет верхнюю панель окна.

        qframelesswindow регистрирует каждую TitleBar как фильтр событий окна,
        но при замене только откладывает её удаление. На Python 3.14 / PyQt6
        6.11 старая панель иногда успевает получить WindowStateChange уже во
        время очистки Python-объекта, когда maxBtn в нём больше нет.
        """
        previous_title_bar = getattr(self, "titleBar", None)
        if previous_title_bar is not None and previous_title_bar is not title_bar:
            self.removeEventFilter(previous_title_bar)

        super().setTitleBar(title_bar)

    def _sync_titlebar_icon_from_application(self) -> None:
        """Показывает уже готовый общий значок в окончательной верхней панели.

        Вместо стандартной картинки qfluentwidgets ставим логотип, который по
        клику делает оборот. Стандартный iconLabel только прячем: TitleBar
        продолжает писать в него при windowIconChanged.
        """
        app = QApplication.instance()
        title_bar = getattr(self, "titleBar", None)
        set_icon = getattr(title_bar, "setIcon", None)
        if app is None or not callable(set_icon):
            return

        icon = app.windowIcon()
        if icon.isNull():
            return
        set_icon(icon)

        icon_label = getattr(title_bar, "iconLabel", None)
        layout = getattr(title_bar, "hBoxLayout", None)
        if icon_label is None or layout is None:
            return

        logo = title_bar.findChild(SpinningLogo)
        if logo is None:
            logo = SpinningLogo(icon, box_size=TITLEBAR_LOGO_BOX_SIZE, parent=title_bar)
            index = layout.indexOf(icon_label)
            layout.insertWidget(
                max(0, index),
                logo,
                0,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            )
            icon_label.hide()
        else:
            logo.set_icon(icon)

    def _install_preset_file_drop_filter(self) -> None:
        """Принимает TXT над всем окном, пока открыта страница preset-ов."""
        app = QApplication.instance()
        if app is None:
            return
        # На Windows setAcceptDrops(True) регистрирует OLE drop-зону. Проводник
        # выбирает её вместо WM_DROPFILES, но Windows блокирует OLE при переносе
        # в повышенное окно. Оставляем Qt-путь другим ОС, а Windows — только
        # системный WM_DROPFILES, разрешённый ниже через message filter.
        self.setAcceptDrops(current_platform().desktop.uses_qt_file_drop())
        self._preset_file_drop_filter = WindowPresetFileDropFilter(
            self,
            target_resolver=self._current_preset_file_drop_target,
            language_resolver=self._current_ui_language,
        )
        if current_platform().desktop.uses_qt_file_drop():
            # На Windows drag-событий Qt нет (см. выше), а фильтр на всё
            # приложение иначе проверял бы каждое событие каждого объекта.
            app.installEventFilter(self._preset_file_drop_filter)
        self._register_windows_file_drop()
        # Событий наведения при переносе Windows повышенному окну не даёт,
        # поэтому подсказку включает опрос косвенных признаков переноса.
        self._drag_hover_detector = current_platform().desktop.create_drag_hover_detector(
            self,
            on_hover_start=self._preset_file_drop_filter.show_hover_hint,
            on_hover_end=self._preset_file_drop_filter.hide_hover_hint,
        )
        if self._drag_hover_detector is not None:
            self._drag_hover_detector.start()

    def _register_windows_file_drop(self) -> None:
        """Привязывает WM_DROPFILES к текущему системному HWND окна."""
        # К тому же HWND привязаны уведомления «сеанс заблокирован» и «дисплей
        # выключен»: по ним анимации перестают рисовать кадры в пустоту.
        self._windows_file_drop_enabled = current_platform().desktop.bind_window(self)

    def event(self, event):
        result = super().event(event)
        if (
            event.type() == QEvent.Type.WinIdChange
            and hasattr(self, "_preset_file_drop_filter")
        ):
            # Qt может пересоздать HWND после изменения оконных флагов. Старое
            # разрешение Windows относится только к прежнему HWND, поэтому
            # сразу привязываем системный приём к уже созданному новому HWND.
            self._register_windows_file_drop()
        return result

    def _current_preset_file_drop_target(self):
        from ui.window_adapter import get_current_page

        page = get_current_page(self)
        action = getattr(page, "import_dropped_preset_files", None)
        return page if callable(action) else None

    def _current_ui_language(self) -> str:
        from ui.navigation.text_sync import resolve_ui_language

        return resolve_ui_language(self)

    # ------------------------------------------------------------------
    # Background tint (Mica + semi-transparent Qt background layer)
    # ------------------------------------------------------------------

    def _normalBackgroundColor(self) -> QColor:  # noqa: N802
        """Override: inject semi-transparent tint when Mica is active.

        FluentWidget._normalBackgroundColor() returns QColor(0,0,0,0) when
        Mica is enabled, making the Qt surface fully transparent. By returning
        our _mica_tint_color instead, the background is painted as a
        semi-transparent fill BELOW all content widgets, so the tint blends
        with the DWM Mica backdrop without covering text or controls.
        """
        try:
            if self.isMicaEffectEnabled():
                return self._mica_tint_color
        except Exception:
            hidden_error()
        return super()._normalBackgroundColor()

    def _updateBackgroundColor(self) -> None:  # noqa: N802
        """Не перерисовывает всё окно, когда цвет фона не изменился.

        qfluentwidgets зовёт это на каждый вход и уход курсора, щелчок и
        получение фокуса окном и каждый раз запускает анимацию цвета; её
        кадры вызывают update() всего окна. У окна нет отдельных цветов для
        наведения и нажатия, поэтому почти всегда цвет прежний, а окно со
        всеми страницами и боковым меню перерисовывалось впустую.
        """
        try:
            idle = self.backgroundColorAni.state() != QAbstractAnimation.State.Running
            if idle and QColor(self.backgroundColor) == QColor(self._normalBackgroundColor()):
                return
        except Exception:
            hidden_error()
        super()._updateBackgroundColor()

    def set_tint_overlay(self, r: int, g: int, b: int, alpha: int) -> None:
        """Update the Mica tint color (painted below content, above Mica backdrop).

        alpha=0  → pure Mica (no tint)
        alpha=200 → strong tint but content still readable (drawn on top)
        """
        self._mica_tint_color = QColor(r, g, b, max(0, min(255, alpha)))
        try:
            self._updateBackgroundColor()
        except Exception:
            hidden_error()

    def clear_tint_overlay(self) -> None:
        """Reset tint to fully transparent (pure Mica or default background)."""
        self._mica_tint_color = QColor(0, 0, 0, 0)
        try:
            self._updateBackgroundColor()
        except Exception:
            hidden_error()

    def prepare_transparent_mica_background(self) -> None:
        """Готовит прозрачный фон перед отключением Mica на Windows 11."""
        self._darkBackgroundColor = QColor(0, 0, 0, 0)
        self._lightBackgroundColor = QColor(0, 0, 0, 0)

    # ------------------------------------------------------------------
    # Navigation helpers
    # ------------------------------------------------------------------

    def addSeparatorToNav(self):
        """Add a separator line in the navigation."""
        self.navigationInterface.addSeparator()

    # ------------------------------------------------------------------
    # Background image support (for РКН Тян preset)
    # ------------------------------------------------------------------

    # Фон больше экрана не нужен: исходник уменьшается один раз при загрузке.
    _BG_SOURCE_MAX_SIZE = QSize(2560, 1600)

    def set_background_image(self, path: str | None) -> None:
        """Set a full-window background image (dimmed). Pass None to hide."""
        if not hasattr(self, '_bg_label'):
            self._bg_label = QLabel(self)
            self._bg_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._bg_rawpath = None
            self._bg_source = None
        if path is None:
            # Прячем и отпускаем картинки, чтобы выключенный фон не занимал память.
            self._bg_label.hide()
            self._bg_label.clear()
            self._bg_rawpath = None
            self._bg_source = None
            return
        if path != self._bg_rawpath or self._bg_source is None:
            source = QPixmap(path)
            if source.isNull():
                return
            if source.width() > self._BG_SOURCE_MAX_SIZE.width() or source.height() > self._BG_SOURCE_MAX_SIZE.height():
                source = source.scaled(
                    self._BG_SOURCE_MAX_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            self._bg_source = source
        self._bg_rawpath = path
        self._rescale_bg()
        self._bg_label.lower()
        self._bg_label.show()

    def _rescale_bg(self) -> None:
        """Rescale and dim the background image to current window size."""
        source = getattr(self, '_bg_source', None)
        if not hasattr(self, '_bg_label') or source is None:
            return
        pm = source.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        dimmed = QPixmap(pm.size())
        dimmed.fill(QColor(0, 0, 0, 0))
        p = QPainter(dimmed)
        p.drawPixmap(0, 0, pm)
        p.fillRect(dimmed.rect(), QColor(0, 0, 0, 155))
        p.end()
        self._bg_label.setPixmap(dimmed)
        self._bg_label.setGeometry(self.rect())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale_bg()
        event_filter = getattr(self, "_preset_file_drop_filter", None)
        overlay = getattr(event_filter, "_overlay", None)
        sync_geometry = getattr(overlay, "sync_geometry", None)
        if callable(sync_geometry):
            sync_geometry()
        if self.findChild(QWidget, "onboardingTourOverlay", Qt.FindChildOption.FindDirectChildrenOnly) is not None:
            from ui.onboarding import sync_onboarding_overlay_geometry

            sync_onboarding_overlay_geometry(self)
