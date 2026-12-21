"""Подсказки сервера: лучшие стратегии у провайдера человека — для сайта, для подсети адреса и для вида
соединения. Файл кладётся рядом с базой оркестратора; движок читает его сам (пул не меняется, меняется только
порядок проб для нового сайта, свой опыт важнее)."""

from __future__ import annotations

import json
from pathlib import Path


def hints_path() -> Path:
    from config.runtime_layout import APPLICATION_PATHS

    return Path(APPLICATION_PATHS.user_dir) / "orchestra" / "hints.json"


def refresh(sender, path: Path | None = None) -> str:
    """Скачать подсказки, если изменились: «new», «same» или «failed»."""
    target = path or hints_path()
    meta = target.with_suffix(".etag")
    headers = {}
    try:
        if target.exists():
            headers["If-None-Match"] = meta.read_text(encoding="ascii").strip()
    except OSError:
        pass
    status, body, reply_headers = sender.get("hints", headers)
    if status == 304:
        return "same"
    if status != 200:
        return "failed"
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "failed"
    if not isinstance(data, dict) or data.get("schema") != 1:
        return "failed"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(target)
    etag = {k.lower(): v for k, v in reply_headers.items()}.get("etag", "")
    if etag:
        meta.write_text(etag, encoding="ascii")
    return "new"
