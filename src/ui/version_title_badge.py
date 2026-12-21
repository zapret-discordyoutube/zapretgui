"""Номер версии в верхней панели окна — отдельной плашкой, по клику открывает «Обновления» и проверяет обновление.

Владелец 2026-12-21: «код обновлений должен быть как в Zapret KVN — кликабельным и отдельной плашкой». Название окна
в панели остаётся «Zapret2», а версия переезжает в плашку рядом (окно в панели задач и при Alt+Tab по-прежнему
называется «Zapret2 v…»).
"""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QSizePolicy
from qfluentwidgets import TransparentPushButton, setCustomStyleSheet

from app.ui_texts import tr as tr_catalog
from ui.accessibility import set_control_accessibility
from ui.fluent_widgets import set_tooltip
from ui.theme_semantic import get_semantic_palette
from ui.title_badge_paint import badge_qss, current_theme_name, paint_badge_body

VERSION_TITLE_BADGE_OBJECT_NAME = "versionTitleBadge"


def title_without_version(title: str) -> str:
    """«Zapret2 v22.0.1.63» -> «Zapret2»: версию показывает плашка."""
    text = str(title or "")
    head, sep, _tail = text.rpartition(" v")
    return head if sep and head else text


def _qss(theme_name: str) -> str:
    palette = get_semantic_palette(theme_name)
    return badge_qss(f"#{VERSION_TITLE_BADGE_OBJECT_NAME}", fg=palette.neutral_badge_fg, left_padding=10)


class VersionTitleBadge(TransparentPushButton):
    """Кнопка-плашка «v22.0.1.63». Кнопка, а не надпись: клик по ней не начинает перетаскивание окна."""

    def __init__(self, version: str, parent=None, *, language_provider: Callable[[], str | None]):
        super().__init__(parent)
        self._version = str(version or "")
        self._language_provider = language_provider
        self.setObjectName(VERSION_TITLE_BADGE_OBJECT_NAME)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedHeight(22)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        setCustomStyleSheet(self, _qss("light"), _qss("dark"))
        self.setText(f"v{self._version}")
        self.adjustSize()
        self.retranslate()

    def retranslate(self) -> bool:
        tooltip = tr_catalog(
            "titlebar.version.tooltip",
            language=self._language_provider(),
            default="Открыть «Обновления» и проверить обновление",
        )
        set_tooltip(self, tooltip)
        set_control_accessibility(self, name=f"Версия программы {self._version}: открыть обновления", description=tooltip)
        return False

    def paintEvent(self, event) -> None:  # noqa: N802
        palette = get_semantic_palette(current_theme_name())
        paint_badge_body(self, background=palette.neutral_badge_bg, hover_background=palette.neutral_badge_bg_hover)
        super().paintEvent(event)


__all__ = ["VERSION_TITLE_BADGE_OBJECT_NAME", "VersionTitleBadge", "title_without_version"]
