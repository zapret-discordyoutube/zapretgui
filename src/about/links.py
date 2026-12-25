"""Every place the program can open for a person, by one short name: the pages, the console and an agent use the same list."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from about import commands


@dataclass(frozen=True, slots=True)
class Place:
    title: str
    open: Callable[[], object]


def _urls():
    from config import urls

    return urls


def _premium_bot():
    from donater.commands import open_extend_bot

    return open_extend_bot()


PLACES: dict[str, Place] = {
    "wiki": Place("справка на сайте", lambda: commands.open_docs_home()),
    "youtube-course": Place("видеокурс", lambda: commands.open_link("https://www.youtube.com/playlist?list=PLa6yzOvgEWW0F1PL0D8pOPI8lD_rfLL1s")),
    "android": Place("версия для Android", lambda: commands.open_link(_urls().ANDROID_URL)),
    "chats": Place("папка с чатами в Telegram", lambda: commands.open_telegram_folder("xjPs164MI7AxZWE6")),
    "support-telegram": Place("поддержка в Telegram", lambda: commands.open_telegram("zaprethelp")),
    "support-discord": Place("поддержка в Discord", lambda: commands.open_discord("https://discord.gg/kkcBDG2uws")),
    "support-site": Place("обращения на сайте", lambda: commands.open_support_discussions()),
    "links-channel": Place("канал со ссылками", lambda: commands.open_telegram("runetvpnyoutubediscord")),
    "news": Place("новости в Telegram", lambda: commands.open_telegram("bypassblock")),
    "mastodon": Place("Mastodon", lambda: commands.open_link("https://mastodon.social/@zapret")),
    "bastyon": Place("Bastyon", lambda: commands.open_link("https://bastyon.com/zapretgui")),
    "source": Place("исходный код", lambda: commands.open_github(_urls().GIT_REPO_URL)),
    "premium-bot": Place("бот Premium", lambda: _premium_bot()),
    "premium-guide": Place("как подключить Premium", lambda: commands.open_link(_urls().PREMIUM_GUIDE_URL)),
    "kvn-channel": Place("канал Zapret KVN", lambda: commands.open_telegram("vpndiscordyooutube")),
    "kvn-bot": Place("бот Zapret KVN", lambda: commands.open_telegram("zapretvpns_bot", start="gui_about_kvn")),
    "kvn-source": Place("исходный код Zapret KVN", lambda: commands.open_github(_urls().KVN_REPO_URL)),
}

__all__ = ["PLACES", "Place"]
