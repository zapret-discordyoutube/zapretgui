"""Передача знаний оркестратора на другое устройство по одноразовому коду (владелец 2026-12-22).

Одно устройство собирает выученное (какая стратегия какой сайт открывает, закрепления, запреты человека), шифрует и кладёт
на сервер отчётов; второе по коду забирает, расшифровывает и добавляет к своему. Где оба устройства — дома или в разных
городах — всё равно.

- Код — 12 знаков (60 бит случайности). Из него считаются и номер посылки, и ключи: сервер видит только номер и
  зашифрованные байты, прочитать их не может. Файла со знаниями на диске нет — копировать вручную нечего.
- Посылка живёт полчаса и отдаётся одному устройству, после приёма сервер её удаляет.
- Свой опыт важнее чужого: сайт, который здесь уже открывался, посылка не меняет.
- Провайдер тот же — переносится всё. Другой — закрепления не ставятся: удачные стратегии придут советом «пробовать
  первыми», ведь у другого провайдера блокировка может быть иной.

Без Qt: страница зовёт send() и receive() в фоне.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import zlib
from dataclasses import dataclass, replace

from log.log import log
from orchestra import knowledge_copy
from orchestra.native_store import OrchestraStore

SCHEMA = 1
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # без I, L, O, U: их путают с 1, 0 и V
CODE_LEN = 12
# русская раскладка: буквы, которые выглядят как латинские; O, I и L читаются как цифры
_LOOKALIKE = str.maketrans("АВСЕНКМОРТХУOILЗ", "ABCEHKM0PTXY0113")
_SALT = b"zapret-orchestra-transfer-1"
_PART = 12 * 1024      # знаков base64 в одном запросе: ответы длиннее ~16 КБ в России иногда замирают
_TRIES = 4
MAX_PLAIN = 8 * 1024 * 1024
MAX_ROWS = 40_000
# у другого провайдера чужая удача — только совет: вес одной пробы, а не доказанный опыт; три лучших на сайт по порядку
_ADVICE_OK = (1.0, 0.8, 0.6)
# «поддельный сервер DNS» и адреса без имени говорят только о сети, где это выучено
_LOCAL_POOLS = frozenset({"dns"})

TEXTS = {
    "bad_code": "В коде должно быть 12 знаков, например 7K3M-Q9XA-42TB",
    "no_package": "По этому коду ничего нет: проверьте знаки. Код действует 30 минут и срабатывает один раз",
    "taken": "Эти знания уже забрало другое устройство. Создайте новый код",
    "too_many": "Слишком много попыток подряд. Подождите 10 минут",
    "damaged": "Посылка повреждена или код введён с ошибкой",
    "newer": "Знания собраны более новой программой: обновите Zapret на этом устройстве",
    "empty": "Передавать пока нечего: оркестратор ещё ничего не выучил",
    "offline": "Сервер Zapret не отвечает. Проверьте интернет и попробуйте ещё раз",
    "server": "Сервер Zapret не принял запрос. Попробуйте позже",
}


class TransferError(Exception):
    """Текст ошибки — готовая фраза для человека; reason — короткое имя для журнала и отчётов."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(TEXTS.get(reason, TEXTS["server"]))
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Sent:
    code: str
    sites: int
    seconds_left: int


@dataclass(frozen=True)
class Received:
    sites: int          # сайтов в посылке
    added: int          # сайтов, о которых здесь ничего не знали
    kept: int           # сайтов, где остался свой опыт
    locks: int          # поставлено закреплений
    same_network: bool
    restarted: bool = False
    copied: bool = False  # прежние знания сохранены, их можно вернуть (orchestra.knowledge_copy)

    @property
    def text(self) -> str:
        parts = [f"Новых сайтов: {self.added}"]
        if self.locks:
            parts.append(f"закреплено стратегий: {self.locks}")
        if self.kept:
            parts.append(f"ваш опыт сохранён для сайтов: {self.kept}")
        text = ", ".join(parts) + "."
        if not self.same_network:
            text += " Провайдер другой, поэтому стратегии перенесены как советы: оркестратор попробует их первыми и сам закрепит те, что подойдут."
        if self.copied:
            text += " Прежние знания сохранены: их вернёт кнопка «Вернуть прежние»."
        return text


# ---- код и шифр ----------------------------------------------------------------------------------------------------


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def show_code(code: str) -> str:
    return "-".join(code[i:i + 4] for i in range(0, len(code), 4))


def read_code(text: str) -> str:
    """Код из того, что ввёл человек: пробелы, дефисы, регистр и похожие русские буквы не мешают."""
    code = "".join(ch for ch in str(text or "").upper() if ch.isalnum()).translate(_LOOKALIKE)
    if len(code) != CODE_LEN or any(ch not in ALPHABET for ch in code):
        raise TransferError("bad_code")
    return code


def _keys(code: str) -> tuple[str, bytes, bytes]:
    raw = hashlib.scrypt(code.encode("ascii"), salt=_SALT, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=80)
    return raw[:16].hex(), raw[16:48], raw[48:80]


def seal(package: dict, code: str) -> tuple[str, bytes]:
    """(номер посылки, зашифрованные байты): AES-256-CTR и HMAC-SHA256 поверх номера и шифра."""
    from telegram_proxy.proxy.aes_ctr import aes_ctr_crypt

    name, key, mac = _keys(code)
    plain = zlib.compress(json.dumps(package, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9)
    iv = os.urandom(16)
    body = iv + aes_ctr_crypt(key, iv, plain)
    return name, body + hmac.new(mac, name.encode() + body, hashlib.sha256).digest()


def unseal(blob: bytes, code: str) -> dict:
    from telegram_proxy.proxy.aes_ctr import aes_ctr_crypt

    name, key, mac = _keys(code)
    body, tag = blob[:-32], blob[-32:]
    if len(body) <= 16 or not hmac.compare_digest(tag, hmac.new(mac, name.encode() + body, hashlib.sha256).digest()):
        raise TransferError("damaged", "подпись не сошлась")
    unpacker = zlib.decompressobj()
    try:
        plain = unpacker.decompress(aes_ctr_crypt(key, body[:16], body[16:]), MAX_PLAIN)
        if unpacker.unconsumed_tail:
            raise TransferError("damaged", "слишком большая")
        package = json.loads(plain.decode("utf-8"))
    except (zlib.error, UnicodeDecodeError, ValueError) as error:
        raise TransferError("damaged", str(error)) from error
    if not isinstance(package, dict):
        raise TransferError("damaged", "не посылка")
    if package.get("schema") != SCHEMA:
        raise TransferError("newer")
    return package


# ---- что передаётся ------------------------------------------------------------------------------------------------

_STAT_SQL = "SELECT pool, host, id, ok, fail, t, ms, nms, kbs, nkbs FROM host_stat ORDER BY t DESC LIMIT ?"


def collect(store: OrchestraStore, version: str = "") -> dict:
    """Знания из базы оркестратора. Работающий движок не мешает: он сохраняет выученное каждые 10 секунд."""
    def useful(row) -> bool:
        # адреса без имени, где ничего не вышло, — это выключенные участники раздач и игр, а не знания
        return "/" not in row[1] or (row[3] or 0) >= 1

    stats = [list(row) for row in store.rows(_STAT_SQL, (MAX_ROWS,))]
    if not stats:  # база старого движка без столбцов скорости
        stats = [[*row, None, None, None, None] for row in
                 store.rows("SELECT pool, host, id, ok, fail, t FROM host_stat ORDER BY t DESC LIMIT ?", (MAX_ROWS,))]
    return {
        "schema": SCHEMA,
        "version": version,
        "made": int(time.time()),
        "stats": [[*row[:3], *(_short(value) for value in row[3:])] for row in stats if useful(row)],
        "locks": [list(row) for row in store.rows("SELECT pool, host, id, t FROM host_lock")],
        "user_locks": [list(row) for row in store.rows("SELECT pool, host, id FROM user_lock")],
        "user_blocks": [list(row) for row in store.rows("SELECT pool, host, id FROM user_block")],
        "strategies": [list(row) for row in store.rows("SELECT pool, id, ok, fail, t FROM strategy_stat")],
    }


def _short(value):
    """Три знака после запятой: точнее не нужно, а посылка вдвое меньше."""
    return round(value, 3) if isinstance(value, float) and abs(value) < 1e6 else int(value) if isinstance(value, float) else value


def sites_in(package: dict) -> set[tuple[str, str]]:
    return {(row[0], row[1]) for part in ("stats", "locks", "user_locks") for row in package.get(part) or []}


def _text(value: object, limit: int = 253) -> str:
    text = value if isinstance(value, str) else ""
    return text if 0 < len(text) <= limit and text.isprintable() else ""


def _number(value: object, top: float) -> float:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value == value
    return min(max(float(value), 0.0), top) if ok else 0.0


def _clean(package: dict) -> dict:
    """Посылка пришла из сети: дальше идут только строки и числа ожидаемого вида."""
    from orchestra.defaults import ASKEY_ALL

    now = time.time() + 86400

    def rows(name: str, width: int, pool_only: bool = False):
        for row in (package.get(name) or [])[:MAX_ROWS] if isinstance(package.get(name), list) else ():
            if not isinstance(row, list) or len(row) != width or row[0] not in ASKEY_ALL:
                continue
            names = row[1:2] if pool_only else row[1:3]
            if all(_text(value) for value in names):
                yield row

    def optional(value: object, top: float):
        return None if value is None else _number(value, top)

    return {
        "stats": [(r[0], r[1], r[2], _number(r[3], 1e6), _number(r[4], 1e6), _number(r[5], now), optional(r[6], 6e5),
                   None if r[7] is None else int(_number(r[7], 250)), optional(r[8], 1e7), None if r[9] is None else int(_number(r[9], 250)))
                  for r in rows("stats", 10)],
        "locks": [(r[0], r[1], r[2], _number(r[3], now)) for r in rows("locks", 4)],
        "user_locks": [tuple(r) for r in rows("user_locks", 3)],
        "user_blocks": [tuple(r) for r in rows("user_blocks", 3)],
        "strategies": [(r[0], r[1], _number(r[2], 1e6), _number(r[3], 1e6), _number(r[4], now)) for r in rows("strategies", 5, True)],
    }


def _advice(stats: list[tuple]) -> list[tuple]:
    """До трёх стратегий на сайт, которые у отправителя работали, лучшая первой."""
    sites: dict[tuple[str, str], list[tuple]] = {}
    for row in stats:
        if row[3] >= 1.0 and row[3] > row[4]:
            sites.setdefault(row[:2], []).append(row)
    now = time.time()
    result = []
    for (pool, host), rows in sites.items():
        rows.sort(key=lambda r: (-r[3] / (r[3] + r[4] + 1.0), r[2]))
        result += [(pool, host, row[2], weight, 0.0, now, None, None, None, None) for row, weight in zip(rows, _ADVICE_OK)]
    return result


def merge(store: OrchestraStore, package: dict, *, same_network: bool) -> Received:
    """Добавить чужие знания к своим; движок в это время остановлен (runner.apply_user_change)."""
    data = _clean(package)
    worked = {(p, h) for p, h in store.rows("SELECT DISTINCT pool, host FROM host_stat WHERE ok >= 0.5")}
    own_locks = {(p, h) for table in ("host_lock", "user_lock") for p, h in store.rows(f"SELECT pool, host FROM {table}")}
    pinned = {(p, h) for p, h in store.rows("SELECT pool, host FROM user_lock")}
    own_blocks = set(store.rows("SELECT pool, host, id FROM user_block"))
    known = worked | own_locks
    sites = sites_in(data)

    def foreign(pool: str, host: str) -> bool:
        """Чужое знание, которое здесь нужно и не привязано к чужой сети."""
        return (pool, host) not in known and (same_network or (pool not in _LOCAL_POOLS and "/" not in host))

    statements: list[tuple[str, tuple]] = []
    added: set[tuple[str, str]] = set()
    rows = data["stats"] if same_network else _advice(data["stats"])
    for pool, host, sid, ok, fail, t, ms, nms, kbs, nkbs in rows:
        if not foreign(pool, host):
            continue
        added.add((pool, host))
        statements.append(("INSERT OR REPLACE INTO host_stat(pool, host, id, ok, fail, t, ms, nms, kbs, nkbs) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (pool, host, sid, ok, fail, t, ms, nms, kbs, nkbs)))
    locks = 0
    if same_network:
        for pool, host, sid, t in data["locks"]:
            if foreign(pool, host) and (pool, host, sid) not in own_blocks:
                statements.append(("INSERT OR IGNORE INTO host_lock VALUES(?,?,?,?)", (pool, host, sid, t)))
                added.add((pool, host))
                locks += 1
    # решения самого человека переносятся всегда, но не поверх решений, принятых на этом устройстве
    for pool, host, sid in data["user_locks"]:
        if (pool, host) not in pinned and (pool, host, sid) not in own_blocks:
            statements.append(("INSERT OR IGNORE INTO user_lock VALUES(?,?,?)", (pool, host, sid)))
            added.add((pool, host))
            locks += 1
    for pool, host, sid in data["user_blocks"]:
        if (pool, host) not in own_locks:
            statements.append(("INSERT OR IGNORE INTO user_block VALUES(?,?,?)", (pool, host, sid)))
    if same_network:
        for row in data["strategies"]:
            statements.append(("INSERT OR IGNORE INTO strategy_stat VALUES(?,?,?,?,?)", row))
    store.add_learned(statements)
    return Received(sites=len(sites), added=len(added), kept=len(sites & known), locks=locks, same_network=same_network)


# ---- сервер --------------------------------------------------------------------------------------------------------


def _sender():
    from reports.identity import install_id, reports_dir
    from reports.sender import Sender

    folder = reports_dir()
    return Sender(folder / "sender.json"), install_id(folder)


def _ask(sender, route: str, payload: dict, good: int) -> dict:
    """Один запрос с повторами: молчание сети — обычное дело, отказ сервера — сразу ошибка."""
    from reports.sender import encode

    body = encode({"schema": 1, **payload})
    for attempt in range(_TRIES):
        answer = sender.post(route, body)
        if answer.status == good:
            return answer.body
        reason = str(answer.body.get("error") or "")
        busy = answer.status == 429 and not reason  # частые запросы придержал веб-сервер, а не служба: подождать и повторить
        if answer.status is not None and answer.status < 500 and not busy:
            raise TransferError({"no_package": "no_package", "taken": "taken", "too_many": "too_many", "rate": "too_many"}.get(reason, "server"),
                                f"{route}: {answer.status} {reason}")
        time.sleep(1.0 + attempt)
    raise TransferError("offline", route)


def _note(result: str, reason: str = "", **facts) -> None:
    try:
        from reports.public import submit_feature

        submit_feature("orchestra", "knowledge", result, reason=reason, **facts)
    except Exception as error:  # отчёт не должен мешать передаче
        log(f"Передача знаний: отчёт не записан: {error}", "DEBUG")


def send(store: OrchestraStore, *, version: str = "", link=None) -> Sent:
    """Собрать, зашифровать и отправить знания. Возвращает код для второго устройства."""
    started = time.monotonic()
    try:
        package = collect(store, version)
        sites = len(sites_in(package))
        if not sites and not package["user_blocks"]:
            raise TransferError("empty")
        code = new_code()
        name, blob = seal(package, code)
        text = base64.b64encode(blob).decode("ascii")
        parts = [text[i:i + _PART] for i in range(0, len(text), _PART)]
        sender, install = link or _sender()
        answer: dict = {}
        for number, data in enumerate(parts, 1):
            answer = _ask(sender, "transfer", {"install_id": install, "transfer_id": name, "part": number, "parts": len(parts), "data": data}, 202)
    except TransferError as error:
        log(f"Передача знаний: не отправлены ({error.reason}{': ' + error.detail if error.detail else ''})", "WARNING")
        _note("send_fail", error.reason)
        raise
    took = time.monotonic() - started
    log(f"Передача знаний: отправлены — сайтов {sites}, {len(blob) / 1024:.0f} КБ, частей {len(parts)}, {took:.1f} с, сеть AS{answer.get('asn') or '?'}", "INFO")
    _note("sent", ms=round(took * 1000))
    return Sent(code=show_code(code), sites=sites, seconds_left=int(answer.get("left") or 1800))


def fetch(code_text: str, *, link=None) -> tuple[dict, bool]:
    """(посылка, тот же ли провайдер) по коду; посылка на сервере остаётся, пока не вызван finish()."""
    code = read_code(code_text)
    name, _key, _mac = _keys(code)
    sender, install = link or _sender()
    parts, number, total, answer = [], 1, 1, {}
    while number <= total:
        answer = _ask(sender, "transfer/take", {"install_id": install, "transfer_id": name, "part": number}, 200)
        total = int(answer.get("parts") or 1)
        parts.append(str(answer.get("data") or ""))
        number += 1
    try:
        blob = base64.b64decode("".join(parts), validate=True)
    except ValueError as error:
        raise TransferError("damaged", str(error)) from error
    asn, from_asn = answer.get("asn"), answer.get("from_asn")
    log(f"Передача знаний: получено {len(blob) / 1024:.0f} КБ, частей {total}, сеть здесь AS{asn or '?'}, там AS{from_asn or '?'}", "INFO")
    return unseal(blob, code), bool(asn) and asn == from_asn


def finish(code_text: str, *, link=None) -> None:
    """Знания записаны: сервер удаляет посылку. Не вышло — она сама исчезнет через полчаса."""
    name, _key, _mac = _keys(read_code(code_text))
    sender, install = link or _sender()
    try:
        _ask(sender, "transfer/take", {"install_id": install, "transfer_id": name, "part": 1, "done": True}, 200)
    except TransferError as error:
        log(f"Передача знаний: посылка не удалена сразу ({error.reason})", "DEBUG")


def receive(code_text: str, apply, *, link=None) -> Received:
    """Забрать знания по коду и добавить к своим. apply(change) пишет в базу, когда движок стоит, и возвращает,
    был ли он перезапущен (OrchestraService._apply)."""
    started = time.monotonic()
    try:
        package, same = fetch(code_text, link=link)
        box: list[Received] = []

        def change(store: OrchestraStore) -> None:
            try:
                saved = knowledge_copy.save(store, knowledge_copy.RECEIVE)
            except (OSError, sqlite3.Error) as error:  # без копии чужое не принимается: вернуться было бы не к чему
                log(f"Передача знаний: прежние знания не сохранились в копию, чужие не приняты: {error}", "WARNING")
                return
            got = merge(store, package, same_network=same)
            box.append(replace(got, copied=saved))

        restarted = bool(apply(change))
        if not box:
            raise TransferError("server", "запись в базу не дошла")
    except TransferError as error:
        log(f"Передача знаний: не приняты ({error.reason}{': ' + error.detail if error.detail else ''})", "WARNING")
        _note("receive_fail", error.reason)
        raise
    finish(code_text, link=link)
    done = box[0]
    took = time.monotonic() - started
    log(f"Передача знаний: приняты — в посылке сайтов {done.sites}, новых {done.added}, закреплений {done.locks}, свой опыт остался у {done.kept}, "
        f"провайдер {'тот же' if done.same_network else 'другой: только советы'}, программа отправителя {package.get('version') or '?'}, {took:.1f} с", "INFO")
    _note("received", "same_network" if done.same_network else "other_network", ms=round(took * 1000))
    return Received(**{**done.__dict__, "restarted": restarted})
