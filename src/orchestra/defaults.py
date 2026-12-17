"""Постоянные оркестратора: пулы (протоколы) и системные запреты.

Пул — ключ key= строки orchestra в шаблоне. Системный запрет: стратегия pass (ничего не делать)
не выбирается для сайтов, которые точно заблокированы (список ниже; движок получает его файлом skip_pass).
"""

from __future__ import annotations


# Пулы оркестратора (ключ key= строки orchestra в шаблоне)
ASKEY_ALL = ["tls", "http", "quic", "discord", "wireguard", "mtproto", "dns", "stun", "unknown", "tcp_other"]
TCP_ASKEYS = ["tls", "http", "mtproto", "tcp_other"]
UDP_ASKEYS = ["quic", "discord", "wireguard", "dns", "stun", "unknown"]
PROTO_TO_ASKEY = {
    "tls": "tls",
    "http": "http",
    "udp": "quic",
    "unknown": "unknown",
    "quic": "quic",
    "discord": "discord",
    "wireguard": "wireguard",
    "mtproto": "mtproto",
    "dns": "dns",
    "stun": "stun",
    "tcp_other": "tcp_other",
}

# Стратегия «ничего не делать»: для сайтов из списка ниже она точно не поможет
PASS_STRATEGY = "pass"

# Домены для которых strategy=1 (pass) заблокирована по умолчанию - они точно заблокированы РКН
# При загрузке blocked_strategies автоматически добавляется s1 для этих доменов
DEFAULT_BLOCKED_PASS_DOMAINS = {
    # Discord
    "discord.com", "discordapp.com", "discord.gg", "discord.media", "discordapp.net",
    # YouTube / Google Video
    "youtube.com", "googlevideo.com", "ytimg.com", "yt3.ggpht.com", "youtu.be",
    "ggpht.com", "googleusercontent.com", "youtube-nocookie.com",
    # Google
    "google.com", "google.ru", "googleapis.com", "gstatic.com",
    "googleadservices.com", "googlesyndication.com", "googletagmanager.com",
    "googleanalytics.com", "google-analytics.com", "doubleclick.net",
    "dns.google", "withgoogle.com", "withyoutube.com",
    # Twitch
    "twitch.tv", "twitchcdn.net",
    # Twitter/X
    "twitter.com", "x.com", "twimg.com",
    # Instagram
    "instagram.com", "cdninstagram.com", "igcdn.com", "ig.me",
    # Facebook / Meta
    "facebook.com", "fbcdn.net", "fb.com", "fb.me",
    # WhatsApp
    "whatsapp.com", "whatsapp.net",
    # TikTok
    "tiktok.com", "tiktokcdn.com", "musical.ly",
    # Spotify
    "spotify.com", "spotifycdn.com",
    # Netflix
    "netflix.com", "nflxvideo.net",
    # Steam
    "steampowered.com", "steamcommunity.com", "steamstatic.com",
    # Roblox
    "roblox.com", "rbxcdn.com",
    # Reddit
    "reddit.com", "redd.it", "redditmedia.com",
    # GitHub
    "github.com", "githubusercontent.com",
    # Rutracker
    "rutracker.org"
}


def is_default_blocked_pass_domain(hostname: str) -> bool:
    """
    Проверяет, является ли домен дефолтно заблокированным для strategy=1.

    Args:
        hostname: Имя домена

    Returns:
        True если домен или его родительский домен в DEFAULT_BLOCKED_PASS_DOMAINS
    """
    if not hostname:
        return False
    hostname = hostname.lower().strip().rstrip('.')  # Normalize: lowercase, trim, remove trailing dots
    # Точное совпадение
    if hostname in DEFAULT_BLOCKED_PASS_DOMAINS:
        return True
    # Проверка субдоменов (cdn.discord.com -> discord.com)
    for domain in DEFAULT_BLOCKED_PASS_DOMAINS:
        if hostname.endswith("." + domain):
            return True
    return False
