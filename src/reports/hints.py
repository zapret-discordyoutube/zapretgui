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
    write_engine_file(data, target.with_suffix(".tsv"))
    etag = {k.lower(): v for k, v in reply_headers.items()}.get("etag", "")
    if etag:
        meta.write_text(etag, encoding="ascii")
    return "new"


def engine_lines(data: dict) -> list[str]:
    """Строки файла для движка (orch_engine.c, load_hints): «T|S|N|P <таб> пул <таб> ключ <таб> id,id,...», лучшие первыми."""
    lines = []
    for kind, table in (("T", data.get("targets")), ("S", data.get("subnets"))):
        for key, ids in (table or {}).items():
            target, _, pool = str(key).rpartition("|")
            clean = [str(i) for i in (ids or []) if _plain(str(i))][:5]
            if target and pool and clean and _plain(target) and _plain(pool):
                lines.append(f"{kind}\t{pool}\t{target}\t{','.join(clean)}")
    # хостинг сервера: для сайта и подсети, которых ещё никто не знает (сервер пишет сеть -> хостинг -> стратегии)
    hosters: dict[str, list[tuple[str, str]]] = {}
    for key, ids in (data.get("hosters") or {}).items():
        hoster, _, pool = str(key).rpartition("|")
        clean = [str(i) for i in (ids or []) if _plain(str(i))][:5]
        if hoster and clean and _plain(pool):
            hosters.setdefault(hoster, []).append((pool, ",".join(clean)))
    for net, hoster in (data.get("nets") or {}).items():
        if _plain(str(net)):
            lines += [f"N\t{pool}\t{net}\t{ids}" for pool, ids in hosters.get(str(hoster), ())]
    for pool, ids in (data.get("protos") or {}).items():
        clean = [str(i) for i in (ids or []) if _plain(str(i))][:5]
        if clean and _plain(str(pool)):
            lines.append(f"P\t{pool}\t-\t{','.join(clean)}")
    return lines


def _plain(text: str) -> bool:
    return bool(text) and not any(ch in text for ch in "\t\r\n,")


def write_engine_file(data: dict, path: Path) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(line + "\n" for line in engine_lines(data)), encoding="utf-8")
    tmp.replace(path)


def engine_hints_path(data_path: str) -> str:
    """Путь файла подсказок для аргумента hints= оркестратора (тот же каталог, что у его базы)."""
    return str(Path(data_path) / "hints.tsv")
