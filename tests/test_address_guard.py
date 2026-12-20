"""orchestra.address_guard: закрытые адреса сайтов в режимах Zapret 1/2 (владелец 2026-12-20: «сделай во всех режимах»)."""

from orchestra.address_fallback import AddressProbe, Fallback
from orchestra.address_guard import AddressGuard


def _guard(**over):
    state = {"mode_ok": True, "applied": [], "rechecked": [], "probed": []}
    verdicts = over.pop("verdicts", {"66.254.114.41": "ip_banned"})
    kw = dict(
        active=lambda: state["mode_ok"],
        hosts_names=lambda ip: ["users.wix.com"] if ip == "193.233.112.67" else [],
        recheck_hosts=lambda ip: state["rechecked"].append(ip),
        is_relay=lambda ip: False,
        in_hosts_block=lambda host: False,
        is_home=lambda ip: ip.startswith("77.88."),
        busy=lambda: False,
        probe=lambda ip, port=443: state["probed"].append(ip) or AddressProbe(verdicts.get(ip, "sni_block")),
        names_on_closed=lambda ip: ["www.pornhub.com"],
        find=lambda name, bad: Fallback(name, bad, "66.254.114.40", 1),
        apply=lambda found: state["applied"].append((found.host, found.ip)) or True,
        spawn=lambda fn: fn(),
    )
    kw.update(over)
    return AddressGuard(**kw), state


def _unreach(ip, host="", app="chrome.exe"):
    return {"ev": "unreach", "ip": ip, "host": host, "port": 443, "app": app}


def test_a_browser_address_closed_by_ip_gets_a_working_one_in_hosts():
    guard, state = _guard()
    guard.on_event(_unreach("66.254.114.41", "www.pornhub.com"))
    assert state["applied"] == [("www.pornhub.com", "66.254.114.40")]
    # the name without the browser's DNS: taken from the neighbours' certificates
    guard2, state2 = _guard()
    guard2.on_event(_unreach("66.254.114.41"))
    assert state2["applied"] == [("www.pornhub.com", "66.254.114.40")]


def test_nothing_is_written_when_the_address_is_not_closed_or_it_is_not_a_site():
    guard, state = _guard()
    guard.on_event(_unreach("104.21.1.1", "example.org"))  # the probe says the name is cut, not the address
    guard.on_event(_unreach("149.154.170.100", app="Telegram.exe"))  # no site behind Telegram's addresses
    guard.on_event(_unreach("192.168.1.10", "nas.local"))
    guard.on_event(_unreach("77.88.55.242", "ya.ru"))  # a Russian service is never closed
    assert state["applied"] == [] and state["probed"] == ["104.21.1.1"]


def test_a_silent_hosts_relay_is_left_to_hosts_and_the_orchestrator_mode_to_the_orchestrator():
    guard, state = _guard()
    guard.on_event(_unreach("193.233.112.67", "users.wix.com"))
    assert state["rechecked"] == ["193.233.112.67"] and state["probed"] == []
    guard, state = _guard()
    state["mode_ok"] = False
    guard.on_event(_unreach("66.254.114.41", "www.pornhub.com"))
    assert state["probed"] == [] and state["applied"] == []


def test_one_site_is_searched_at_most_once_in_half_an_hour():
    now = [0.0]
    guard, state = _guard(clock=lambda: now[0])
    guard.on_event(_unreach("66.254.114.41", "www.pornhub.com"))
    guard.on_event(_unreach("66.254.114.41", "www.pornhub.com"))
    now[0] = 1801.0
    guard.on_event(_unreach("66.254.114.41", "www.pornhub.com"))
    assert len(state["applied"]) == 2
