"""The styles the widget library makes live as long as the program.

qfluentwidgets gives a menu (RoundMenu: "fusion") and on Windows also tables and fields (updateDynamicStyle: "windowsvista") a new
style of their own. Qt keeps a bare pointer to it, and only the Python half of the widget keeps the style alive. After
deleteLater() the garbage collector may take the Python half before Qt takes the widget: the style is gone, and the next layout or
repaint calls a function of a deleted object. The program died so in the press test of 2026-12-26 (the menu «DNS for all» of the
hosts page was built anew), and the journals call such a crash «a thread not of Python».

One style of a name for everybody, owned by the application: nothing can outlive it, and it is not made again for every menu.
"""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication, QStyle, QStyleFactory

_kept: dict[str, QStyle] = {}


class KeptStyleFactory:
    """Stands in the place of QStyleFactory in the modules of the library."""

    @staticmethod
    def create(name: str) -> QStyle | None:
        style = _kept.get(name)
        if style is None:
            style = QStyleFactory.create(name)
            if style is None:
                return None
            style.setParent(QApplication.instance())
            _kept[name] = style
        return style

    keys = staticmethod(QStyleFactory.keys)


def keep_library_styles() -> None:
    from qfluentwidgets.common import style_sheet
    from qfluentwidgets.components.widgets import menu

    for module in (style_sheet, menu):
        module.QStyleFactory = KeptStyleFactory


__all__ = ["KeptStyleFactory", "keep_library_styles"]
