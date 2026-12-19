"""Сети российских сервисов: сводка файла и проверка адреса (страница «Белый список»)."""

from __future__ import annotations

import socket

from orchestra import home_networks


TEXT = """# шапка
# updated: 2026-12-19
# source: белый список мобильных операторов (hxehex/russia-mobile-internet-whitelist): 30228
# source: Яндекс (AS13238): 47
77.88.0.0/18
77.88.32.0/20
87.240.128.0/18
2a02:6b8::/32
"""


def test_summary_reads_counts_date_and_sources(tmp_path):
    path = tmp_path / "ipset-ru-white.txt"
    path.write_text(TEXT, encoding="utf-8")
    s = home_networks.summary(path)
    assert s.found and (s.v4, s.v6) == (3, 1) and s.updated == "2026-12-19"
    assert s.sources[1] == ("Яндекс (AS13238)", 47)
    assert not home_networks.summary(tmp_path / "missing.txt").found


def test_the_page_texts_say_what_the_list_does():
    from orchestra.ui.whitelist_page import check_text, sources_text, summary_text

    s = home_networks.HomeSummary(v4=30183, v6=58, updated="2026-12-19", sources=[("Яндекс (AS13238)", 47)], found=True)
    assert summary_text(s) == "Сетей IPv4: 30 183, IPv6: 58, обновлено 2026-12-19."
    assert "• Яндекс (AS13238) — 47" in sources_text(s)
    assert "появится с обновлением" in summary_text(home_networks.HomeSummary())
    assert "сначала пробуется без обхода" in check_text("rutube.ru", [("178.248.233.148", True)])
    assert "сразу подбирает стратегию" in check_text("7tv.app", [("37.27.171.121", False)])
    assert "не найден" in check_text("nope.invalid", [])


def test_addresses_and_names_are_checked(tmp_path):
    path = tmp_path / "ipset-ru-white.txt"
    path.write_text(TEXT, encoding="utf-8")
    home = home_networks.load(path)
    assert home.contains("77.88.55.88") and home.contains("2a02:6b8::1")
    assert not home.contains("77.88.64.1") and not home.contains("104.21.0.111") and not home.contains("junk")

    def resolve(name, port, proto=0):
        assert name == "ya.ru"
        return [(socket.AF_INET, 1, 6, "", ("77.88.55.242", port)), (socket.AF_INET6, 1, 6, "", ("2a02:6b8::2:242", port, 0, 0))]

    assert home_networks.check(home, "https://ya.ru/search", resolve) == [("77.88.55.242", True), ("2a02:6b8::2:242", True)]
    assert home_networks.check(home, "104.21.0.111") == [("104.21.0.111", False)]
