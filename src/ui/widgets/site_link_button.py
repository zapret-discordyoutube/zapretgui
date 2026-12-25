"""Кнопка-ссылка на сайт проекта, которая открывается под открытым именем.

Основные имена сайтов проекта (wiki.zapret.moe, git.zapret.moe) в России режут
по TLS. Обычная ``HyperlinkButton`` открыла бы в браузере именно основное имя,
поэтому все ссылки на вики и git в окне — эта кнопка: адрес уходит в браузер
командой ``open url``, которая подставляет открытое имя (``utils.site_links``).
Ссылки на чужие сайты она открывает как есть.
"""

from __future__ import annotations

from qfluentwidgets import HyperlinkButton

from ui.given_commands import open_link

__all__ = ["SiteLinkButton"]


class SiteLinkButton(HyperlinkButton):
    """Ссылка на статью вики или страницу git: открывается под открытым именем сайта."""

    def _onClicked(self) -> None:
        url = self.getUrl()
        if url.isValid():
            open_link(url.toString())
