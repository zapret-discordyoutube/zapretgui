"""The check button of the update card says what it is after a check: win10, 22.0.1.107, «ПРОВЕРИТЬ СНОВА, недоступно» on a live button."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

_KEPT = {"app": QApplication.instance() or QApplication([])}


def test_the_button_is_not_called_unavailable_after_the_check_ended() -> None:
    from updater.ui.update_card import UpdateStatusCard

    card = _KEPT["card"] = UpdateStatusCard()
    for finish in (lambda: card.stop_checking(False, "22.0.1.107"), lambda: card.set_error("нет сети")):
        card.start_checking()
        assert not card.check_btn.isEnabled()
        finish()
        assert card.check_btn.isEnabled()
        assert "недоступно" not in card.check_btn.accessibleName()
