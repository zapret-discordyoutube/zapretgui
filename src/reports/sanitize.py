"""Что никогда не уходит с компьютера: имя пользователя Windows в путях, пароли, ключи, токены и логины прокси.

Имена сайтов и адреса остаются (владелец 2026-12-21: «все имена»). Маскирование идёт до очереди, чтобы ошибка
отправки не могла унести исходный текст.
"""

from __future__ import annotations

import re

_USER_PATH = re.compile(r"(?i)\b([a-z]:[\\/]+(?:users|documents and settings)[\\/]+)([^\\/\r\n\"'<>|:*?]+)")
_HOME_PATH = re.compile(r"(/home/|/Users/)([^/\s\"']+)")
_URL_CREDS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")
_SECRET_KV = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|auth(?:orization)?|pair[_-]?code"
    r"|device[_-]?token|bearer|cookie|session[_-]?id|uuid)(\s*[=:]\s*|\s+)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
)
_TG_SECRET = re.compile(r"(?i)(secret=)[0-9a-z_-]+")
_KEY_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)


def clean(text: str) -> str:
    if not text:
        return ""
    out = _KEY_BLOCK.sub("<private key>", str(text))
    out = _USER_PATH.sub(lambda m: m.group(1) + "<user>", out)
    out = _HOME_PATH.sub(lambda m: m.group(1) + "<user>", out)
    out = _URL_CREDS.sub(lambda m: m.group(1) + "<hidden>@", out)
    out = _TG_SECRET.sub(lambda m: m.group(1) + "<hidden>", out)
    out = _SECRET_KV.sub(lambda m: m.group(1) + m.group(2) + "<hidden>", out)
    return out


def clean_value(value):
    """То же для вложенных словарей и списков события."""
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        return {k: clean_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_value(v) for v in value]
    return value
