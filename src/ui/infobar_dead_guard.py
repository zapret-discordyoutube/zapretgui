"""Удалённая плашка не остаётся в списке показанных.

qfluentwidgets держит список плашек каждого окна, чтобы ставить новую под прежними. Плашку, которую закрыли до появления
окна (программа стартует свёрнутой или окно ещё не показано), Qt всё равно показывает вместе с окном: она попадает в список
заново, уже после своего закрытия, и через миг удаляется. В списке остаётся ссылка на удалённый элемент, и следующая плашка
этого окна падала с «wrapped C/C++ object of type InfoBar has been deleted» (отчёт пользователя 2026-12-22, 22.0.1.84):
уведомление не показывалось. Перед каждым добавлением и удалением список чистится от удалённых.
"""

from __future__ import annotations

from PyQt6 import sip
from utils.hidden_errors import hidden_error

_PATCHED_ATTR = "_zapret_dead_bar_guard_installed"


def _drop_dead(manager) -> int:
    """Убирает удалённые плашки всех окон; возвращает, сколько их было."""
    dropped = 0
    for bars in manager.infoBars.values():
        alive = [bar for bar in bars if not sip.isdeleted(bar)]
        if len(alive) != len(bars):
            dropped += len(bars) - len(alive)
            bars[:] = alive
    if dropped:
        try:
            from log.log import log

            log(f"Плашек, удалённых до показа окна и убранных из списка: {dropped}", "DEBUG")
        except Exception:
            hidden_error()
    return dropped


def install_infobar_dead_bar_guard(manager_cls: type | None = None) -> None:
    """Один раз ставит чистку списка на общий класс, от которого идут все места показа."""
    if manager_cls is None:
        from qfluentwidgets.components.widgets.info_bar import InfoBarManager

        manager_cls = InfoBarManager
    if bool(getattr(manager_cls, _PATCHED_ATTR, False)):
        return
    original_add, original_remove = manager_cls.add, manager_cls.remove

    def add(self, info_bar):
        _drop_dead(self)
        return original_add(self, info_bar)

    def remove(self, info_bar):
        _drop_dead(self)
        return original_remove(self, info_bar)

    manager_cls.add = add
    manager_cls.remove = remove
    setattr(manager_cls, _PATCHED_ATTR, True)


__all__ = ["install_infobar_dead_bar_guard"]
