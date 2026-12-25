"""Сертификаты Windows читаются один раз на программу, а не на каждый скачанный файл."""

from __future__ import annotations

import re
import ssl
import threading
from pathlib import Path

import pytest

from utils import tls_context

SRC = Path(tls_context.__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(tls_context, "_contexts", {})


def test_many_threads_read_the_store_once(monkeypatch):
    made = []
    real = ssl.create_default_context
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: made.append(1) or real(*a, **k))
    got = []
    threads = [threading.Thread(target=lambda: got.append(tls_context.client_context())) for _ in range(16)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert len(made) == 1 and len(got) == 16 and len(set(map(id, got))) == 1


def test_the_two_clients_do_not_mix():
    checked, unchecked = tls_context.client_context(), tls_context.client_context(verify=False)
    assert checked.verify_mode == ssl.CERT_REQUIRED and checked.check_hostname
    assert unchecked.verify_mode == ssl.CERT_NONE and not unchecked.check_hostname


def test_every_file_of_an_update_uses_one_client(monkeypatch):
    """The core of the updates is shared with Zapret KVN and keeps its own client: also one, whatever the number of threads."""
    from zapret_update import fetch
    from zapret_update.fetch import Source, _opener

    monkeypatch.setattr(fetch, "_tls_contexts", {})
    made = []
    real = ssl.create_default_context
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: made.append(1) or real(*a, **k))

    def context(source):
        return next(h for h in _opener(source).handlers if type(h).__name__ == "HTTPSHandler")._context

    a = Source("a", lambda name: "https://a/" + name)
    b = Source("b", lambda name: "https://b/" + name, verify_ssl=False)
    threads = [threading.Thread(target=lambda: _opener(a)) for _ in range(16)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert len(made) == 1
    assert context(a) is context(a) and context(a).verify_mode == ssl.CERT_REQUIRED
    assert context(b) is context(b) and context(b).verify_mode == ssl.CERT_NONE


def test_nobody_reads_the_store_on_his_own():
    """Свой контекст создаёт только тот, кто его настраивает (utils.dns_wire — свой список корневых и ALPN, тоже один раз)."""
    users = sorted(str(p.relative_to(SRC)).replace("\\", "/") for p in SRC.rglob("*.py")
                   if re.search(r"^[^#\n`]*ssl\.create_default_context\(", p.read_text(encoding="utf-8"), re.M))
    assert users == ["utils/dns_wire.py", "utils/tls_context.py", "zapret_update/fetch.py"]
