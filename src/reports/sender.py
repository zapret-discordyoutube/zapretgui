"""Отправка на сервер отчётов: https://<зеркало>/api/zr/v1/<путь>, тело — сжатый JSON.

Имя сервера — то же, что у обновлений (utils.site_links.chosen_host, только из фонового потока). Российская сеть
иногда замораживает соединение с зарубежным сервером примерно после 16 КБ: кусок начинается с 64 КБ, а после
обрыва для этого имени — 8 КБ (так же у Zapret KVN). Каждый запрос — своё короткое соединение.
"""

from __future__ import annotations

import gzip
import json
import time
from dataclasses import dataclass
from pathlib import Path

NORMAL_PART = 64 * 1024
SMALL_PART = 8 * 1024
SMALL_FOR_S = 7 * 86400
SILENT_FOR_S = 3600  # имя, которое не приняло даже маленький кусок, столько не пробуется, если есть другое
TIMEOUT = (6, 20)
USER_AGENT = "Zapret-Reports/1"


@dataclass
class Answer:
    status: int | None  # None — никто не ответил
    body: dict
    retry_after: float = 0.0
    error: str = ""  # почему никто не ответил


def encode(payload: dict) -> bytes:
    return gzip.compress(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6)


class Sender:
    def __init__(self, state_path: Path, *, host_fn=None, post_fn=None, clock=time.time) -> None:
        self._state_path = state_path
        self._host_fn = host_fn
        self._post_fn = post_fn or _post
        self._clock = clock
        self._silent: dict[str, float] = {}

    # части меньшего размера для имени, на котором соединение замерзало ----------------------------------------
    def _state(self) -> dict:
        try:
            return json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, state: dict) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            tmp.replace(self._state_path)
        except OSError:
            pass

    def host(self) -> str:
        if self._host_fn is not None:
            return self._host_fn()
        from utils.site_links import chosen_host, mirror_list

        chosen = chosen_host("git")
        if not self._is_silent(chosen):
            return chosen
        # выбранное имя открывается, а отчёт под ним не доходит: 98 попыток подряд под одним именем (журнал 29.12.2026)
        return next((name for name in mirror_list("git").hosts() if not self._is_silent(name)), chosen)

    def _is_silent(self, host: str) -> bool:
        return self._clock() < self._silent.get(host, 0.0)

    def part_limit(self, host: str) -> int:
        small = self._state().get("small", {})
        return SMALL_PART if self._clock() - float(small.get(host, 0)) < SMALL_FOR_S else NORMAL_PART

    def post(self, route: str, body: bytes) -> Answer:
        host = self.host()
        answer = self._post_fn(f"https://{host}/api/zr/v1/{route}", body)
        if answer.status is None:
            if len(body) > SMALL_PART:
                state = self._state()
                state.setdefault("small", {})[host] = self._clock()
                self._save(state)
            else:
                self._silent[host] = self._clock() + SILENT_FOR_S
            try:
                from utils.site_links import mirror_list

                mirror_list("git").note_failure(host, ConnectionError(f"отчёт {len(body) // 1024} КБ не ушёл: {answer.error or 'нет ответа'}"))
            except Exception:
                pass
        else:
            self._silent.pop(host, None)
        return answer

    def get(self, route: str, headers: dict) -> tuple[int | None, bytes, dict]:
        host = self.host()
        return _get(f"https://{host}/api/zr/v1/{route}", headers)


def _session():
    from utils.http_session import new_session

    session = new_session()
    session.trust_env = False
    session.proxies = {"http": None, "https": None}
    # без «Connection: close»: через Cloudflare он рвал примерно треть запросов (проверка 2026-12-21, 3 из 8);
    # своё короткое соединение и так даёт новая сессия на каждый запрос (session.close() после ответа)
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def _post(url: str, body: bytes) -> Answer:
    from utils.https_dns_fallback import request_with_dns_fallback

    session = _session()
    try:
        response = request_with_dns_fallback(
            session, "POST", url, data=body, timeout=TIMEOUT, verify=True,
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        try:
            data = response.json() if response.content else {}
        except ValueError:
            data = {}
        try:
            retry = float(response.headers.get("Retry-After") or 0)
        except ValueError:
            retry = 0.0
        return Answer(response.status_code, data if isinstance(data, dict) else {}, retry)
    except Exception as exc:
        return Answer(None, {}, error=type(exc).__name__)
    finally:
        session.close()


def _get(url: str, headers: dict) -> tuple[int | None, bytes, dict]:
    from utils.https_dns_fallback import request_with_dns_fallback

    session = _session()
    try:
        response = request_with_dns_fallback(session, "GET", url, timeout=TIMEOUT, verify=True, headers=headers)
        return response.status_code, response.content, dict(response.headers)
    except Exception:
        return None, b"", {}
    finally:
        session.close()
