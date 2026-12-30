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
    runner._watch_provider = lambda event: None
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


def test_layered_probe_tells_a_closed_address_from_a_cut_name_on_real_sockets():
    # owner 2026-12-20: «адрес закрыт» only when the TCP connect gets no answer while other addresses answer; an address
    # that answers TLS for another name, even with a refusal, is open (the name is cut); real sockets, no mocks
    import socket
    import threading

    from orchestra.address_fallback import probe_address

    def server(host, reply):
        s = socket.socket()
        s.bind((host, 0))
        s.listen(4)

        def run():
            while True:
                try:
                    conn, _ = s.accept()
                except OSError:
                    return
                conn.recv(4096)
                if reply:
                    conn.sendall(reply)
                    conn.close()

        threading.Thread(target=run, daemon=True).start()
        return s

    control = server("127.0.0.2", b"")
    port = control.getsockname()[1]
    alert = server("127.0.0.4", bytes.fromhex("15030100020270"))  # TLS alert «unrecognized name»: the server answered
    silent = server("127.0.0.5", b"")  # takes the hello and never answers
    try:
        kw = dict(timeout=0.5, ping=None, control=("127.0.0.2",), control_port=port, recheck_after=0)
        assert probe_address("127.0.0.3", port=port, **kw).verdict == "ip_banned"  # nothing listens there
        assert probe_address("127.0.0.3", port=port, timeout=0.5, ping=None, control=("127.0.0.6",), control_port=port, recheck_after=0).verdict == "net_down"
        refused = probe_address("127.0.0.4", port=alert.getsockname()[1], **kw)
        assert refused.verdict == "sni_block" and refused.tls == "refused" and refused.tcp_ms >= 0
        assert probe_address("127.0.0.5", port=silent.getsockname()[1], **kw).verdict == "tls_silent"
    finally:
        for s in (control, alert, silent):
            s.close()


def test_a_fallback_line_goes_when_the_own_address_is_not_closed(tmp_path):
    # owner 2026-12-20 «принцип минимальных изменений»: hosts keeps a fallback address only while every own address of
    # the name is closed by IP; a Russian service's address is never closed. Real sockets for the probe
    import socket
    import threading
    from datetime import datetime, timedelta

    from hosts.address_fallback_block import drop_names, entries, set_entry
    from hosts.address_fallback_block import apply_watch
    from orchestra.address_fallback import probe_address
    from orchestra.fallback_watch import check

    control = socket.socket()
    control.bind(("127.0.0.2", 0))
    control.listen(4)
    port = control.getsockname()[1]
    alert = socket.socket()
    alert.bind(("127.0.0.4", port))
    alert.listen(4)

    def answer():
        while True:
            try:
                conn, _ = alert.accept()
            except OSError:
                return
            conn.recv(4096)
            conn.sendall(bytes.fromhex("15030100020270"))
            conn.close()

    threading.Thread(target=answer, daemon=True).start()
    probe = lambda ip: probe_address(ip, port=port, timeout=0.5, ping=None, control=("127.0.0.2",), control_port=port, recheck_after=0)
    own = {"open.test": ["127.0.0.4"], "closed.test": ["127.0.0.3"], "home.test": ["127.0.0.7"], "unknown.test": []}
    hosts = {"text": "127.0.0.1 localhost\n"}
    read, write = (lambda: hosts["text"]), (lambda text: hosts.update(text=text) or True)
    try:
        for name in own:
            assert set_entry(name, "127.0.0.9", read_hosts_file=read, write_hosts_file=write)
        rows = entries(hosts["text"])
        assert len(rows) == 4
        report = check(read=read, resolve=lambda name: own[name], probe=probe, alive=lambda ip, name: True,
                       search=lambda name, bad: "", is_home=lambda ip: ip == "127.0.0.7",
                       apply=lambda keep, drop, now: apply_watch(keep, drop, now=now, read_hosts_file=read, write_hosts_file=write))
        assert sorted(report.dropped) == ["home.test", "open.test"]
        assert sorted(entries(hosts["text"])) == ["closed.test", "unknown.test"]
        assert "127.0.0.1 localhost" in hosts["text"]
    finally:
        control.close()
        alert.close()


def test_a_short_blip_is_not_a_closed_address():
    # owner's PC 2026-12-20 01:22:57: three addresses silent for a few seconds at once were called closed; the probe now
    # tries again after a pause, and an address that answers then is not closed. Real sockets: the server starts
    # listening during the pause
    import socket

    from orchestra.address_fallback import probe_address

    holder = {}

    def come_up(_seconds):
        s = socket.socket()
        s.bind(("127.0.0.8", 0))
        s.listen(4)
        holder["s"] = s

    probe = probe_address("127.0.0.8", port=1, timeout=0.5, ping=None, control=(), recheck_after=1, sleep=come_up)
    holder["s"].close()
    assert probe.verdict == "net_down"  # nothing on port 1 even after the pause, and no control: not «closed»

    control = socket.socket()
    control.bind(("127.0.0.2", 0))
    control.listen(4)
    port = control.getsockname()[1]
    late = {}

    def listen_now(_seconds):
        s = socket.socket()
        s.bind(("127.0.0.9", port))
        s.listen(4)
        late["s"] = s

    try:
        result = probe_address("127.0.0.9", port=port, timeout=0.5, ping=None, control=("127.0.0.2",), control_port=port,
                               recheck_after=1, sleep=listen_now)
        assert result.verdict != "ip_banned" and result.tcp_ms >= 0
    finally:
        control.close()
        late["s"].close()


def test_a_closed_address_that_answers_again_leaves_the_engine_list(tmp_path):
    # owner's PC 2026-12-20 02:10: three GitHub addresses silent to connect and ping for over 15 s were listed closed,
    # five minutes later they answered; the recheck takes such an address back. Real sockets
    import socket

    from orchestra.closed_addresses import active, add, remove, reopened

    path = str(tmp_path / "closed-ips.txt")
    server = socket.socket()
    server.bind(("127.0.0.11", 0))
    server.listen(4)
    port = server.getsockname()[1]
    try:
        assert add(path, "127.0.0.11") and add(path, "127.0.0.12")
        back = reopened(path, port=port, timeout=0.5)
        assert back == ["127.0.0.11"]
        assert remove(path, back) and sorted(active(path)) == ["127.0.0.12"]
    finally:
        server.close()


def test_address_silent_at_tls_for_any_name_is_redirected_by_the_engine_not_hosts(monkeypatch, tmp_path):
    """owner 2026-12-20: 7tv.io 65.109.41.220 accepts TCP but its TLS is silent for any name, other addresses of 7tv.io
    work: the engine sends the closed address to a working one (WN_REDIRECT), the hosts file stays as it is."""
    import threading

    from hosts import commands, hosts as hosts_file, proxy_domains
    from orchestra import address_fallback
    from orchestra.address_redirect import active
    from orchestra.native_events import format_event
    from orchestra.orchestra_runner import OrchestraRunner
    from utils import probe_gate

    class Now(threading.Thread):
        def start(self):
            self.run()

    monkeypatch.setattr(threading, "Thread", Now)
    monkeypatch.setattr(commands, "names_on_address", lambda ip: [])
    monkeypatch.setattr(proxy_domains, "get_relay_addresses", lambda: [])
    monkeypatch.setattr(hosts_file, "safe_read_hosts_file", lambda: "")
    monkeypatch.setattr(probe_gate, "user_run_active", lambda: False)
    monkeypatch.setattr(address_fallback, "probe_address",
                        lambda ip, port=443: address_fallback.AddressProbe("tls_silent", 120, None, "silent"))
    monkeypatch.setattr(address_fallback, "find_alternative",
                        lambda name, bad: Fallback(name, bad, "95.217.175.63", 1, 4, 4, 4))
    written = []
    monkeypatch.setattr(address_fallback, "apply_fallback", lambda found, **k: written.append(found) or True)

    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner.data_path = str(tmp_path)
    runner._home_set = type("Home", (), {"contains": lambda self, ip: False})()
    runner.is_running = lambda: False
    runner.restart_soon = lambda: False
    events, lines = [], []
    runner._remember_event = events.append
    runner._emit = lines.append
    runner._note_closed = lambda ip: events.append({"closed": ip})
    runner._find_fallback({"ev": "addr_blocked", "host": "7tv.io", "ip": "65.109.41.220", "pool": "tls", "port": 443})

    assert active(runner._redirects_path()) == [("65.109.41.220", "95.217.175.63")]
    assert written == [] and {"closed": "65.109.41.220"} not in events
    done = [event for event in events if event.get("redirect")]
    assert len(done) == 1 and done[0]["ip"] == "95.217.175.63"
    assert "движок ведёт все соединения на 95.217.175.63" in format_event(done[0])
    assert "TLS к адресу режут целиком" in format_event(events[0])


def test_a_closed_video_server_is_only_remembered_and_each_server_gets_its_own_probe(monkeypatch, tmp_path):
    """2026-12-22: another address under a googlevideo.com name answers the film with 400/421, while the player has a spare
    server in every film. So no search and no redirect: the address goes to the closed list and the engine refuses it."""
    import threading

    from hosts import commands, hosts as hosts_file, proxy_domains
    from orchestra import address_fallback
    from orchestra.address_redirect import active
    from orchestra.closed_addresses import active as closed
    from orchestra.native_events import format_event
    from orchestra.orchestra_runner import OrchestraRunner
    from utils import probe_gate

    class Now(threading.Thread):
        def start(self):
            self.run()

    monkeypatch.setattr(commands, "names_on_address", lambda ip: [])
    monkeypatch.setattr(proxy_domains, "get_relay_addresses", lambda: [])
    monkeypatch.setattr(hosts_file, "safe_read_hosts_file", lambda: "")
    monkeypatch.setattr(probe_gate, "user_run_active", lambda: False)
    verdicts = {"173.194.165.8": "tls_silent", "74.125.156.7": "ip_banned", "188.254.91.172": "sni_block"}
    monkeypatch.setattr(address_fallback, "probe_address",
                        lambda ip, port=443: address_fallback.AddressProbe(verdicts[ip], 40, None, "silent"))
    searched = []
    monkeypatch.setattr(address_fallback, "find_alternative",
                        lambda name, bad: searched.append(bad) or Fallback(name, bad, "173.194.1.1", 1, 1, 1, 1))
    monkeypatch.setattr(address_fallback, "apply_fallback", lambda found, **k: searched.append(found) or True)

    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner.data_path = str(tmp_path)
    runner._home_set = type("Home", (), {"contains": lambda self, ip: False})()
    runner._watch_closed = lambda: None
    runner.restart_soon = lambda: False
    events = []
    runner._remember_event = events.append
    runner._emit = lambda text: None
    monkeypatch.setattr(threading, "Thread", Now)
    for ip in verdicts:  # the same site three times in a row: every server is judged by itself
        runner._find_fallback({"ev": "addr_blocked", "host": "googlevideo.com", "ip": ip, "pool": "tls", "port": 443})

    assert [event["bad_ip"] for event in events] == list(verdicts)
    assert searched == [] and active(runner._redirects_path()) == []
    assert sorted(closed(runner._closed_ips_path())) == ["173.194.165.8", "74.125.156.7"]
    assert "у плеера есть запасной" in format_event(events[0]) and "у плеера есть запасной" in format_event(events[1])
    assert address_fallback.has_spare_servers("rr1---sn-a.googlevideo.com#6") and not address_fallback.has_spare_servers("notgooglevideo.com")


def test_the_fallback_watch_keeps_needed_lines_alive_and_drops_the_rest():
    """Владелец 2026-12-20: строка на сутки, но сайт должен открываться всегда — фоновый модуль продлевает строку,
    пока родной адрес закрыт, меняет запасной, когда тот умер, и убирает строку, когда родной открылся."""
    from datetime import datetime, timedelta

    from hosts.address_fallback_block import apply_watch, entries, set_entry
    from orchestra.address_fallback import AddressProbe
    from orchestra.fallback_watch import check

    start = datetime(2026, 12, 20, 18, 0)
    hosts = {"text": "127.0.0.1 localhost\n"}
    read, write = (lambda: hosts["text"]), (lambda text: hosts.update(text=text) or True)
    for name, ip in (("7tv.io", "95.217.175.63"), ("dead.example", "10.9.9.9"), ("open.example", "10.1.1.1"),
                     ("redir.example", "10.2.2.2")):
        assert set_entry(name, ip, now=start, read_hosts_file=read, write_hosts_file=write)
    # 7tv.io: one address of five is closed — the browser may get exactly that one, the line stays
    dns = {"7tv.io": ["46.62.197.208", "65.109.41.220", "95.217.169.88"], "dead.example": ["10.8.8.8"],
           "open.example": ["10.5.5.5", "10.5.5.6"], "redir.example": ["10.6.6.6"]}
    verdicts = {"65.109.41.220": "tls_silent", "46.62.197.208": "sni_block", "95.217.169.88": "sni_block",
                "10.8.8.8": "ip_banned", "10.5.5.5": "sni_block", "10.5.5.6": "sni_block", "10.6.6.6": "sni_block"}
    writes = []

    def run(now, **over):
        kw = dict(read=read, resolve=lambda name: dns[name], probe=lambda ip: AddressProbe(verdicts[ip]),
                  alive=lambda ip, name: ip != "10.9.9.9", search=lambda name, bad: "10.7.7.7",
                  redirected=frozenset({"10.6.6.6"}),
                  apply=lambda keep, drop, now: writes.append((dict(keep), set(drop))) or apply_watch(
                      keep, drop, now=now, read_hosts_file=read, write_hosts_file=write))
        kw.update(over)
        return check(now=now, **kw)

    # half an hour later: the reopened site goes, the dead fallback is replaced, the rest is left alone (no renewal yet)
    report = run(start + timedelta(minutes=30))
    assert report.dropped == ["open.example"] and report.replaced == {"dead.example": "10.7.7.7"}
    assert sorted(report.kept) == ["7tv.io", "redir.example"] and report.renewed == []
    rows = entries(hosts["text"])
    assert sorted(rows) == ["7tv.io", "dead.example", "redir.example"] and rows["dead.example"][0] == "10.7.7.7"
    # the PC was off for 30 hours: the expired lines are still needed and come back for a day
    later = start + timedelta(hours=30)
    report = run(later)
    assert sorted(report.renewed) == ["7tv.io", "dead.example", "redir.example"]
    rows = entries(hosts["text"])
    assert rows["7tv.io"] == ("95.217.175.63", later + timedelta(hours=24))
    # no network: nothing is decided and nothing is written
    count = len(writes)
    report = run(later + timedelta(hours=20), probe=lambda ip: AddressProbe("net_down"))
    assert report.offline and len(writes) == count
    # an address silent at TLS for any name keeps its line (BlockCheck «Записать в hosts», 7tv.io 2026-12-20)
    assert "7tv.io" in entries(hosts["text"])


def test_the_watch_finds_the_closed_original_even_when_dns_gives_only_the_fallback(tmp_path):
    """e2e win10 2026-12-20: reference DNS from the US answered ru.wikipedia.org with the fallback address itself, the
    watch could not tell the original reopened and kept the line. The closed address is remembered when it is written."""
    from datetime import datetime

    from hosts.address_fallback_block import apply_watch, entries, set_entry
    from orchestra.address_fallback import AddressProbe
    from orchestra.fallback_watch import check, remember_original, stored_originals

    path = str(tmp_path / "originals.json")
    assert remember_original("ru.wikipedia.org", "185.15.59.224", path=path)
    assert stored_originals(path) == {"ru.wikipedia.org": ["185.15.59.224"]}
    now = datetime(2026, 12, 20, 21, 0)
    hosts = {"text": "127.0.0.1 localhost\n"}
    read, write = (lambda: hosts["text"]), (lambda text: hosts.update(text=text) or True)
    assert set_entry("ru.wikipedia.org", "208.80.153.224", now=now, read_hosts_file=read, write_hosts_file=write)
    report = check(now=now, read=read, resolve=lambda name: ["208.80.153.224"], probe=lambda ip: AddressProbe("sni_block"),
                   alive=lambda ip, name: True, search=lambda name, bad: "", originals=stored_originals(path),
                   apply=lambda keep, drop, now: apply_watch(keep, drop, now=now, read_hosts_file=read, write_hosts_file=write))
    assert report.dropped == ["ru.wikipedia.org"] and entries(hosts["text"]) == {}


def test_an_address_with_tls_cut_for_any_name_and_no_working_sibling_gets_no_strategies(tmp_path):
    """User log 2026-12-20: Google over IPv6 (2001:4860:4828:7716::) accepted TCP, TLS silent for any name, no other
    address found — 90 failures on 47 strategies. Such an address goes into the engine's closed list (no strategies)
    and comes back when it answers a handshake again, not merely a TCP connect (it always accepts that)."""
    import time

    from orchestra.closed_addresses import active, add, reopened

    path = str(tmp_path / "closed-ips.txt")
    assert add(path, "2001:4860:4828:7716::", tls=True) and add(path, "66.254.114.41")
    assert set(active(path)) == {"2001:4860:4828:7716::", "66.254.114.41"}
    line = open(path, encoding="ascii").read()
    assert "2001:4860:4828:7716:: " in line and line.count(" tls") == 1  # the engine reads «ip until» and ignores the rest

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    connect = lambda address, wait: Conn()  # every address accepts TCP
    assert reopened(path, connect=connect, tls_answers=lambda ip: False) == ["66.254.114.41"]
    assert sorted(reopened(path, connect=connect, tls_answers=lambda ip: True)) == ["2001:4860:4828:7716::", "66.254.114.41"]
    assert all(until > time.time() for until in active(path).values())


def test_runner_puts_a_tls_cut_address_without_a_sibling_into_the_closed_list(monkeypatch, tmp_path):
    import threading

    from hosts import commands, hosts as hosts_file, proxy_domains
    from orchestra import address_fallback
    from orchestra.orchestra_runner import OrchestraRunner
    from utils import probe_gate

    class Now(threading.Thread):
        def start(self):
            self.run()

    monkeypatch.setattr(threading, "Thread", Now)
    monkeypatch.setattr(commands, "names_on_address", lambda ip: [])
    monkeypatch.setattr(proxy_domains, "get_relay_addresses", lambda: [])
    monkeypatch.setattr(hosts_file, "safe_read_hosts_file", lambda: "")
    monkeypatch.setattr(probe_gate, "user_run_active", lambda: False)
    monkeypatch.setattr(address_fallback, "probe_address",
                        lambda ip, port=443: address_fallback.AddressProbe("tls_silent", 400, True, "silent"))
    monkeypatch.setattr(address_fallback, "find_alternative", lambda name, bad: Fallback(name, bad, "", 3, 2, 10, 4))
    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner.data_path = str(tmp_path)
    runner._home_set = type("Home", (), {"contains": lambda self, ip: False})()
    closed = []
    runner._note_closed = lambda ip, tls=False: closed.append((ip, tls))
    runner._remember_event = lambda e: None
    runner._emit = lambda t: None
    runner._find_fallback({"ev": "addr_blocked", "host": "www.google.com", "ip": "2001:4860:4828:7716::", "pool": "tls", "port": 443})
    assert closed == [("2001:4860:4828:7716::", True)]
