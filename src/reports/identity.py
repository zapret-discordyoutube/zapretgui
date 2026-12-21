"""Номер установки и короткий код «ZAP-XXXX-XXXX-XXXX», по которому отчёты находятся на сервере."""

from __future__ import annotations

import re
import secrets
from pathlib import Path

_ID = re.compile(r"^[0-9a-f]{32}$")


def reports_dir() -> Path:
    from config.runtime_layout import APPLICATION_PATHS

    return Path(APPLICATION_PATHS.user_dir) / "reports"


def install_id(root: Path | None = None) -> str:
    """32 шестнадцатеричных знака (128 случайных бит); файл не читается — заводится новый номер."""
    folder = root or reports_dir()
    path = folder / "install-id"
    try:
        value = path.read_text(encoding="ascii").strip()
        if _ID.match(value):
            return value
    except (OSError, UnicodeDecodeError):
        pass
    value = secrets.token_hex(16)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(value, encoding="ascii")
        tmp.replace(path)
    except OSError:
        pass
    return value


def short_code(value: str) -> str:
    """Первые 12 знаков номера группами по четыре — так же считает сервер."""
    head = (value or "")[:12].upper()
    if len(head) < 12:
        return "ZAP-????-????-????"
    return f"ZAP-{head[:4]}-{head[4:8]}-{head[8:12]}"
