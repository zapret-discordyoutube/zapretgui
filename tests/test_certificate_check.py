"""Браузер отверг ответ и без обхода: программа сама смотрит, чей это сертификат (отчёт 22.0.1.90, zws1.web.telegram.org)."""

from __future__ import annotations

import threading

from orchestra import certificate_check
from orchestra.native_events import format_event
from orchestra.orchestra_runner import OrchestraRunner

HOSTS = "# list\n1.1.1.1 other.org\n149.154.167.220 web.telegram.org ZWS1.web.telegram.org # from a site\n9.9.9.9 zws1.web.telegram.org\n"
FIELDS = {"subjectAltName": (("DNS", "*.telegram.org"), ("DNS", "telegram.org")), "issuer": ((("commonName", "GoDaddy"),),)}


def _event(**extra):
    return {"t": 0, "ev": "browser_refuses", "pool": "tls", "host": "telegram.org", "sni": "zws1.web.telegram.org", "ip": "149.154.167.220",
            "port": 443, "app": "msedge.exe", "strategy": "pass", "alert": 0, "n": 1, **extra}


def test_the_first_line_of_the_hosts_file_wins():
    assert certificate_check.hosts_line_ip("zws1.web.telegram.org", HOSTS) == "149.154.167.220"
    assert certificate_check.hosts_line_ip("list", HOSTS) == "" == certificate_check.hosts_line_ip("from", HOSTS)


def test_a_foreign_certificate_behind_a_hosts_line_is_named_with_the_line_to_remove():
    found = certificate_check.look("149.154.167.220", "zws1.web.telegram.org", verify=lambda *a: 62, info=lambda *a, **k: FIELDS, hosts_text=HOSTS)
    assert found == {"cert": "foreign", "cert_for": "*.telegram.org, telegram.org", "cert_by": "GoDaddy", "hosts_line": True}
    line = format_event(_event(**found))
    assert "чужой сертификат (для *.telegram.org, telegram.org), а не для zws1.web.telegram.org" in line
    assert "уберите строку «149.154.167.220 zws1.web.telegram.org»" in line and "Стратегии ни при чём" in line


def test_a_refusal_behind_a_filter_is_not_called_a_refusal_without_bypass():
    assert "отверг ответ сайта и без обхода" in format_event(_event())
    line = format_event(_event(strategy="multisplit_midsld"))
    assert "отверг ответ сайта с любой стратегией" in line and "без обхода" not in line


def test_the_report_learns_whose_certificate_it_was(monkeypatch):
    from reports import features

    sent = []
    monkeypatch.setattr(features, "_submit", lambda *args, **fields: sent.append((args, fields)))
    certificate_check.look("149.154.167.220", "zws1.web.telegram.org", verify=lambda *a: 62, info=lambda *a, **k: FIELDS, hosts_text=HOSTS)
    assert sent == [(("site", "certificate", "foreign"), {"host": "zws1.web.telegram.org", "ip": "149.154.167.220",
                                                         "cert_for": "*.telegram.org, telegram.org", "by_hosts": 1})]


def test_the_other_verdicts():
    def text(code, fields=FIELDS):
        return format_event(_event(**certificate_check.look("5.5.5.5", "as.tbank.ru", verify=lambda *a: code, info=lambda *a, **k: fields, hosts_text="")))

    assert "выпустил «GoDaddy», которому Windows не доверяет" in text(20) and "hosts" not in text(20)
    assert "просрочен" in text(10) and "он в порядке" in text(0) and "чаще всего" in text(None)
    assert "выпустил центр, которому" in text(20, {})


def test_the_runner_looks_once_per_name_and_address(monkeypatch):
    runner = OrchestraRunner.__new__(OrchestraRunner)
    seen, lines, done, looks = [], [], threading.Event(), []
    runner._remember_event = seen.append
    runner._emit = lambda text: (lines.append(text), done.set())
    runner._note_unreachable = lambda event: None
    monkeypatch.setattr("hosts.commands.names_on_address", lambda ip: [])
    monkeypatch.setattr(certificate_check, "look", lambda ip, name, port: looks.append(name) or {"cert": "foreign", "cert_for": "*.telegram.org"})
    runner._handle_event(_event())
    assert done.wait(5) and len(seen) == 1 and "чужой сертификат" in lines[0]
    again = _event()
    assert runner._check_certificate(again) is False and again["cert"] == "foreign" and looks == ["zws1.web.telegram.org"]
    old_engine = _event(sni="")  # an older engine tells only the group name: nothing to look at
    assert runner._check_certificate(old_engine) is False and "cert" not in old_engine
