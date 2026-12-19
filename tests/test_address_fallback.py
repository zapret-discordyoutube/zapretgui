"""Другой адрес сайта, когда провайдер закрыл его адрес (владелец 2026-12-18: playtester.io на 216.150.1.1)."""

from __future__ import annotations

from datetime import datetime, timedelta

from hosts import address_fallback_block as block
from hosts.hosts_blocks import BLOCK_ADDRESS_FALLBACK, parse_hosts_blocks
from orchestra.address_fallback import Fallback, apply_fallback, find_alternative


def test_search_takes_the_dns_answer_that_answers_and_skips_the_closed_address():
    probed = []

    found = find_alternative(
        "playtester.io",
        "216.150.1.1",
        resolve=lambda host: ["216.150.1.1", "76.76.21.21", "2a00::1"],
        neighbours=lambda known: ["216.150.1.2"],
        sweep=lambda ips: {ip: 10.0 for ip in ips if ip != "216.150.1.2"},
        probe=lambda ip, host: probed.append(ip) or ip == "76.76.21.21",
    )
    assert (found.host, found.bad_ip, found.ip, found.tried) == ("playtester.io", "216.150.1.1", "76.76.21.21", 1)
    assert "216.150.1.1" not in probed and "2a00::1" not in probed


def test_nothing_alive_means_no_fallback():
    found = find_alternative(
        "x.io", "1.2.3.4", resolve=lambda host: ["1.2.3.5"], neighbours=lambda known: [],
        sweep=lambda ips: {ip: 5.0 for ip in ips}, probe=lambda ip, host: False,
    )
    assert found.ip == "" and found.tried == 6  # PROBE_LIMIT: DNS-адрес и ближние номера той же подсети
    assert not apply_fallback(found, write=lambda *a: True, flush=lambda: None)


def test_block_lives_a_day_and_keeps_other_lines():
    content = "127.0.0.1 localhost\n"
    store = {"text": content}
    now = datetime(2026, 12, 18, 21, 0)
    ok = block.set_entry("playtester.io", "76.76.21.21", now=now,
                         read_hosts_file=lambda: store["text"], write_hosts_file=lambda text: store.update(text=text) or True)
    assert ok
    text = store["text"]
    assert text.startswith("127.0.0.1 localhost\n")
    assert block.BLOCK_BEGIN in text and "76.76.21.21 playtester.io # until 2026-12-19T21:00" in text
    assert block.entries(text) == {"playtester.io": ("76.76.21.21", now + timedelta(hours=24))}
    # the hosts page knows whose lines these are
    assert any(item.kind == BLOCK_ADDRESS_FALLBACK and item.count == 1 for item in parse_hosts_blocks(text))
    # a day later the line goes by itself, and so does the empty block
    block.drop_expired(now=now + timedelta(hours=25),
                       read_hosts_file=lambda: store["text"], write_hosts_file=lambda text: store.update(text=text) or True)
    assert block.BLOCK_BEGIN not in store["text"] and "localhost" in store["text"]


def test_blocked_hosts_relay_rechecks_hosts_instead_of_searching(monkeypatch):
    """Адрес из hosts молчит на десятках стратегий (посредник GeoHide 193.233.112.67, e2e 2026-12-18):
    поиск запасного адреса его не трогает, а адреса hosts перепроверяются сразу."""
    from hosts import commands
    from orchestra import address_fallback
    from orchestra.orchestra_runner import OrchestraRunner

    runner = OrchestraRunner.__new__(OrchestraRunner)
    noted, searched = [], []
    runner._note_unreachable = lambda event: noted.append(event["ip"])
    monkeypatch.setattr(commands, "names_on_address", lambda ip: ["users.wix.com"] if ip == "193.233.112.67" else [])
    monkeypatch.setattr(address_fallback, "find_alternative", lambda *a, **k: searched.append(a))
    runner._find_fallback({"host": "users.wix.com", "ip": "193.233.112.67", "pool": "tls"})
    assert noted == ["193.233.112.67"] and searched == []


def test_a_neighbour_in_the_same_subnet_is_tried_and_the_log_says_how_the_search_went():
    """pornhub 2026-12-18: закрыт 66.254.114.41, работает 66.254.114.40 — соседний номер той же подсети,
    а поиск соседей менял только третье число адреса и «проверил 0»."""
    from orchestra.native_events import format_event

    found = find_alternative(
        "www.pornhub.com", "66.254.114.41",
        resolve=lambda host: ["66.254.114.41"], neighbours=lambda known: [],
        sweep=lambda ips: {ip: 20.0 for ip in ips if ip == "66.254.114.40"},
        probe=lambda ip, host: ip == "66.254.114.40",
    )
    assert (found.ip, found.answers, found.accepted, found.tried) == ("66.254.114.40", 0, 1, 1)
    line = format_event({"t": 0, "ev": "addr_fallback", "pool": "tls", "host": "www.pornhub.com", "ip": found.ip,
                         "bad_ip": "66.254.114.41", "n": found.tried, "answers": found.answers,
                         "candidates": found.candidates, "accepted": found.accepted})
    assert "взят 66.254.114.40" in line and "приняли соединение 1" in line and "от DNS-серверов 0" in line


def test_the_name_on_a_closed_address_comes_from_the_neighbours_certificate():
    """Chrome спрашивает DNS сам (DoH): имени pornhub в кэше Windows нет (e2e 2026-12-18)."""
    from orchestra.address_fallback import names_on_closed_address

    certs = {"66.254.114.40": ["*.pornhub.com", "pornhub.com"], "66.254.114.39": ["*.tube8.com", "tube8.com"]}
    dns = {"www.pornhub.com": ["66.254.114.41"], "pornhub.com": ["66.254.114.41"], "www.tube8.com": ["66.254.114.39"]}
    names = names_on_closed_address(
        "66.254.114.41",
        sweep=lambda ips: {ip: 10.0 for ip in ips if ip in certs},
        cert_names=lambda ip: certs.get(ip, []),
        resolve=lambda name: dns.get(name, []),
    )
    assert names == ["www.pornhub.com", "pornhub.com"]


def test_nameless_closed_address_in_a_browser_is_searched_and_telegram_is_not(monkeypatch):
    from orchestra.orchestra_runner import OrchestraRunner

    runner = OrchestraRunner.__new__(OrchestraRunner)
    searched = []
    runner._note_unreachable = lambda event: None
    runner._find_fallback = lambda event: searched.append(event["ip"])
    runner._remember_event = lambda event: None
    runner._emit = lambda text: None
    runner.lock_callback = runner.unlock_callback = None
    runner._syn_broken_at = {}
    base = {"t": 0, "ev": "unreach", "pool": "tls", "host": "", "port": 443, "n": 2}
    runner._handle_event({**base, "ip": "66.254.114.41", "app": "chrome.exe"})
    runner._handle_event({**base, "ip": "149.154.170.100", "app": "Telegram.exe"})
    assert searched == ["66.254.114.41"]


def test_programs_of_a_site_are_remembered_and_survive_a_restart(tmp_path):
    from orchestra.orchestra_runner import OrchestraRunner
    import threading

    def runner():
        r = OrchestraRunner.__new__(OrchestraRunner)
        r.data_path = str(tmp_path)
        r._events_lock = threading.Lock()
        return r

    first = runner()
    first._note_site_app({"t": 10, "pool": "tls", "host": "kick.com", "app": "chrome.exe"})
    first._note_site_app({"t": 20, "pool": "tls", "host": "kick.com", "app": "game.exe"})
    first._note_site_app({"t": 30, "pool": "tls", "host": "1.2.3.0/24", "app": "game.exe"})  # address keys: no
    first._save_site_apps()
    assert runner().apps_for("tls", "kick.com") == ("game.exe", "chrome.exe")
    assert runner().apps_for("tls", "1.2.3.0/24") == ()


def test_an_address_that_answers_another_name_is_open():
    # pic.cdnx365.com 2026-12-19: «address closed» after six strategies, but example.com got a TLS answer in 0.26 s
    import socket
    import threading

    from orchestra.address_fallback import answers_other_name

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def silent():
        conn, _ = server.accept()
        conn.recv(4096)  # takes the hello and never answers: the handshake does not finish
        threading.Event().wait(2)
        conn.close()

    threading.Thread(target=silent, daemon=True).start()
    assert answers_other_name("127.0.0.1", port=port, timeout=0.5) is False
    server.close()
    assert answers_other_name("127.0.0.1", port=port, timeout=0.5) is False  # refused

    class _Raw:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def settimeout(self, t):
            pass

    class _Wrapped:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    import ssl
    from unittest.mock import patch

    with patch.object(ssl.SSLContext, "wrap_socket", lambda self, raw, server_hostname=None: _Wrapped()):
        assert answers_other_name("192.0.2.1", connect=lambda address: _Raw()) is True


def test_a_tls_refusal_of_the_unknown_name_counts_as_an_answer():
    import ssl
    from unittest.mock import patch

    from orchestra.address_fallback import answers_other_name

    class _Raw:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def settimeout(self, t):
            pass

    def refuse(self, raw, server_hostname=None):
        raise ssl.SSLError(1, "[SSL: TLSV1_ALERT_UNRECOGNIZED_NAME] tlsv1 alert unrecognized name")

    def eof(self, raw, server_hostname=None):
        raise ssl.SSLEOFError(8, "EOF occurred in violation of protocol")

    with patch.object(ssl.SSLContext, "wrap_socket", refuse):
        assert answers_other_name("192.0.2.1", connect=lambda address: _Raw()) is True
    with patch.object(ssl.SSLContext, "wrap_socket", eof):
        assert answers_other_name("192.0.2.1", connect=lambda address: _Raw()) is False
