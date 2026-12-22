"""Передача знаний оркестратора по одноразовому коду (orchestra.knowledge_transfer)."""

from __future__ import annotations

import gzip
import json
import time

import pytest

from orchestra import knowledge_transfer as kt
from orchestra.native_store import OrchestraStore
from reports.sender import Answer


class _Server:
    """Сервер отчётов в памяти: части посылки по номеру, выдача одному устройству."""

    def __init__(self, *, from_asn=12389, to_asn=12389, silent=0):
        self.parts, self.total, self.taker, self.silent = {}, 0, "", silent
        self.from_asn, self.to_asn = from_asn, to_asn
        self.seen: list[bytes] = []

    def post(self, route, body):
        if self.silent:
            self.silent -= 1
            return Answer(None, {})
        raw = gzip.decompress(body)
        self.seen.append(raw)
        data = json.loads(raw)
        key = data["transfer_id"]
        if route == "transfer":
            self.parts[(key, data["part"])], self.total = data["data"], data["parts"]
            return Answer(202, {"left": 1800, "asn": self.from_asn})
        if (key, 1) not in self.parts:
            return Answer(404, {"error": "no_package"})
        if self.taker not in ("", data["install_id"]):
            return Answer(409, {"error": "taken"})
        self.taker = data["install_id"]
        if data.get("done"):
            self.parts.clear()
            return Answer(200, {"done": True})
        return Answer(200, {"parts": self.total, "data": self.parts[(key, data["part"])], "asn": self.to_asn, "from_asn": self.from_asn})


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(kt.time, "sleep", lambda _s: None)


def _store(tmp_path, name) -> OrchestraStore:
    store = OrchestraStore(str(tmp_path / name / "orchestra.sqlite"))
    store.add_learned([])
    return store


def _teacher(tmp_path) -> OrchestraStore:
    store = _store(tmp_path, "a")
    now = time.time()
    stat = "INSERT INTO host_stat(pool, host, id, ok, fail, t, ms, nms) VALUES(?,?,?,?,?,?,?,?)"
    store.add_learned([
        (stat, ("tls", "youtube.com", "good", 40.0, 1.0, now, 90.0, 5)),
        (stat, ("tls", "youtube.com", "so_so", 5.0, 4.0, now, None, None)),
        (stat, ("tls", "youtube.com", "bad", 0.0, 9.0, now, None, None)),
        (stat, ("tls", "x.com", "good", 7.0, 0.0, now, None, None)),
        (stat, ("unknown", "93.100.12.0/24", "good", 0.0, 3.0, now, None, None)),
        (stat, ("discord", "35.217.8.0/24", "voice", 6.0, 0.0, now, None, None)),
        ("INSERT INTO host_lock VALUES(?,?,?,?)", ("tls", "youtube.com", "good", now)),
        ("INSERT INTO strategy_stat VALUES(?,?,?,?,?)", ("tls", "good", 47.0, 1.0, now)),
    ])
    store.set_user_lock("quic", "youtube.com", "pinned")
    store.add_user_block("tls", "x.com", "bad")
    return store


def _apply(store):
    def apply(change):
        change(store)
        return True
    return apply


def _locks(store):
    return {(pool, host): lock.strategy for pool, hosts in store.locks().items() for host, lock in hosts.items()}


def test_a_new_device_on_the_same_provider_knows_everything_at_once(tmp_path):
    teacher, pupil, server = _teacher(tmp_path), _store(tmp_path, "b"), _Server()
    sent = kt.send(teacher, version="22.0.1.76", link=(server, "a" * 32))
    got = kt.receive(sent.code.lower().replace("-", " "), _apply(pupil), link=(server, "b" * 32))
    assert got.same_network and got.restarted and got.locks == 2 and got.kept == 0
    assert _locks(pupil) == {("tls", "youtube.com"): "good", ("quic", "youtube.com"): "pinned"}
    assert pupil.rows("SELECT ok, fail, ms, nms FROM host_stat WHERE host='youtube.com' AND id='good'") == [(40.0, 1.0, 90.0, 5)]
    assert pupil.user_blocks() == {"tls": {"x.com": ["bad"]}}
    assert pupil.rows("SELECT id FROM strategy_stat") == [("good",)]
    assert not server.parts  # после приёма сервер ничего не хранит
    # выключенные участники раздач — не знания
    assert pupil.rows("SELECT 1 FROM host_stat WHERE host LIKE '93.100.%'") == []


def test_the_server_sees_neither_the_code_nor_the_sites(tmp_path):
    server = _Server()
    sent = kt.send(_teacher(tmp_path), link=(server, "a" * 32))
    everything = b"".join(server.seen)
    assert b"youtube" not in everything and sent.code.replace("-", "").encode() not in everything
    assert kt.show_code(kt.read_code(sent.code)) == sent.code


def test_own_experience_is_never_overwritten(tmp_path):
    pupil, server = _store(tmp_path, "b"), _Server()
    pupil.add_learned([("INSERT INTO host_stat(pool, host, id, ok, fail, t) VALUES('tls','youtube.com','mine',3,0,1)", ())])
    pupil.set_user_lock("quic", "youtube.com", "my_pin")
    got = kt.receive(kt.send(_teacher(tmp_path), link=(server, "a" * 32)).code, _apply(pupil), link=(server, "b" * 32))
    assert got.kept == 2 and _locks(pupil) == {("quic", "youtube.com"): "my_pin"}
    assert pupil.rows("SELECT id FROM host_stat WHERE host='youtube.com'") == [("mine",)]
    assert pupil.rows("SELECT id FROM host_stat WHERE host='x.com'") == [("good",)]


def test_another_provider_gets_advice_not_locks(tmp_path):
    pupil, server = _store(tmp_path, "b"), _Server(to_asn=8359)
    got = kt.receive(kt.send(_teacher(tmp_path), link=(server, "a" * 32)).code, _apply(pupil), link=(server, "b" * 32))
    assert not got.same_network and "советы" in got.text
    assert _locks(pupil) == {("quic", "youtube.com"): "pinned"}  # решение самого человека
    assert pupil.rows("SELECT id, ok, fail FROM host_stat WHERE host='youtube.com' ORDER BY ok DESC") == [("good", 1.0, 0.0), ("so_so", 0.8, 0.0)]
    assert pupil.rows("SELECT 1 FROM host_stat WHERE host LIKE '35.217.%'") == []  # сервер звонка рядом с той сетью
    assert pupil.rows("SELECT 1 FROM strategy_stat") == []


def test_codes_typed_by_people():
    assert kt.read_code("7k3m q9xa 42tb") == "7K3MQ9XA42TB"
    assert kt.read_code("АВСЕ-НКМО-РТХУ") == "ABCEHKM0PTXY"  # русская раскладка
    assert kt.read_code("OIL0-0000-0000") == "011000000000"
    for wrong in ("", "7K3M", "7K3M-Q9XA-42TB-1", "7K3M-Q9XA-42T!", "7K3M-Q9XA-42TЖ"):
        with pytest.raises(kt.TransferError) as error:
            kt.read_code(wrong)
        assert error.value.reason == "bad_code"


def test_refusals_are_said_in_words_and_change_nothing(tmp_path):
    pupil, server = _store(tmp_path, "b"), _Server()
    with pytest.raises(kt.TransferError, match="ничего нет"):
        kt.receive("7K3M-Q9XA-42TB", _apply(pupil), link=(server, "b" * 32))
    with pytest.raises(kt.TransferError, match="нечего"):
        kt.send(pupil, link=(server, "a" * 32))
    code = kt.send(_teacher(tmp_path), link=(server, "a" * 32)).code
    server.taker = "c" * 32
    with pytest.raises(kt.TransferError, match="другое устройство"):
        kt.receive(code, _apply(pupil), link=(server, "b" * 32))
    assert pupil.is_empty()


def test_a_silent_network_is_retried_then_named(tmp_path):
    server = _Server(silent=2)
    assert kt.send(_teacher(tmp_path), link=(server, "a" * 32)).sites
    with pytest.raises(kt.TransferError, match="не отвечает"):
        kt.send(_teacher(tmp_path / "again"), link=(_Server(silent=99), "a" * 32))


def test_a_changed_package_is_refused():
    package = {"schema": kt.SCHEMA, "stats": []}
    _name, blob = kt.seal(package, "7K3MQ9XA42TB")
    assert kt.unseal(blob, "7K3MQ9XA42TB") == package
    for broken in (blob[:40] + bytes([blob[40] ^ 1]) + blob[41:], blob[:-1], b""):
        with pytest.raises(kt.TransferError) as error:
            kt.unseal(broken, "7K3MQ9XA42TB")
        assert error.value.reason == "damaged"
    with pytest.raises(kt.TransferError) as error:
        kt.unseal(kt.seal({"schema": 99}, "7K3MQ9XA42TB")[1], "7K3MQ9XA42TB")
    assert error.value.reason == "newer"


def test_rows_of_a_wrong_kind_are_dropped(tmp_path):
    pupil = _store(tmp_path, "b")
    package = {"stats": [["tls", "ok.com", "s", 3, 0, 1, None, None, None, None], ["tls", "x\n.com", "s", 3, 0, 1, None, None, None, None],
                         ["nope", "a.com", "s", 3, 0, 1, None, None, None, None], ["tls", "b.com"], "text",
                         ["tls", "nan.com", "s", float("nan"), -5, 9e99, "x", 1, None, None]],
               "locks": {"a": 1}, "user_blocks": [["tls", 5, "s"]]}
    kt.merge(pupil, package, same_network=True)
    assert [row[0] for row in pupil.rows("SELECT host FROM host_stat ORDER BY host")] == ["nan.com", "ok.com"]
    assert pupil.rows("SELECT ok, fail FROM host_stat WHERE host='nan.com'") == [(0.0, 0.0)]


def test_the_page_shows_the_code_as_a_button_and_takes_a_code(tmp_path):
    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from orchestra.ui.settings_page import OrchestraSettingsPage

    class _Service:
        taken: list[str] = []

        def send_knowledge(self):
            return kt.Sent("7K3M-Q9XA-42TB", 12, 1800)

        def receive_knowledge(self, code):
            self.taken.append(code)
            return kt.Received(5, 5, 0, 2, True, True)

    class _Feature:
        def service(self):
            return service

    service = _Service()
    page = OrchestraSettingsPage(orchestra_feature=_Feature())
    page._reload = lambda: None
    page._transfer_bg.run = lambda fn, done, failed: done(fn())
    assert page.code_btn.isHidden()
    page.send_knowledge_btn.click()
    assert page.code_btn.text() == "7K3M-Q9XA-42TB" and not page.code_btn.isHidden() and "12" in page.code_hint.text()
    page.code_btn.click()
    assert QGuiApplication.clipboard().text() == "7K3M-Q9XA-42TB"
    page.code_edit.setText("abcd")
    page.receive_knowledge_btn.click()
    assert service.taken == ["abcd"] and page.code_edit.text() == "" and page.receive_knowledge_btn.isEnabled()
    page._hide_code()
    assert page.code_btn.isHidden() and page.code_btn.text() == ""
    page.cleanup()
    assert app is not None
