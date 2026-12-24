from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from config import zapret_dns
from dns import dns_providers
from dns.dns_providers import (
    DNS_PROVIDERS,
    STATUS_AT_RISK,
    STATUS_BLOCKED,
    catalog_problems,
    doh_templates,
    find_provider_by_address,
    is_encrypted_only,
    iter_providers,
    network_providers,
)
from dns.page_plans import find_provider_for_dns


class DnsProvidersCatalogTests(unittest.TestCase):
    """Правила списка DNS-серверов страницы «Настройка DNS»."""

    def test_catalog_has_no_problems(self) -> None:
        self.assertEqual(catalog_problems(), [])

    def test_broken_entries_are_reported(self) -> None:
        broken = copy.deepcopy(DNS_PROVIDERS)
        broken["Популярные"]["Копия"] = dict(broken["Популярные"]["Cloudflare"])
        broken["Популярные"]["Дубль"] = {"ipv4": ["9.9.9.1", "9.9.9.1"], "ipv6": ["нет"], "desc": "x", "icon": "fa5s.lock"}
        broken["Популярные"]["Пустой"] = {"ipv4": [], "desc": "", "icon": "", "doh": "http://x", "dot": "x/y", "status": "?"}

        with patch.object(dns_providers, "DNS_PROVIDERS", broken):
            problems = "\n".join(catalog_problems())

        self.assertIn("Копия: адрес 1.1.1.1 уже у сервера Cloudflare", problems)
        self.assertIn("Дубль: адрес IPv4 записан дважды", problems)
        self.assertIn("Дубль: «нет» — не адрес IPv6", problems)
        self.assertIn("Пустой: нет адреса IPv4", problems)
        self.assertIn("Пустой: адрес DoH должен начинаться с https://", problems)
        self.assertIn("Пустой: в «dot» нужно только имя сервера", problems)
        self.assertIn("Пустой: неизвестная пометка состояния", problems)
        self.assertIn("Пустой: нет пояснения или значка", problems)

    def test_every_server_is_recognized_by_its_primary_address(self) -> None:
        """По первому адресу на адаптере программа узнаёт именно этот сервер."""
        for _group, name, data in iter_providers():
            with self.subTest(provider=name):
                mode = data.get("local_proxy", "")
                self.assertEqual(find_provider_for_dns(DNS_PROVIDERS, data["ipv4"], data.get("ipv6", []), mode), name)

    def test_encrypted_modes_share_one_local_address_and_stay_out_of_network_lists(self) -> None:
        modes = {data["local_proxy"]: name for _group, name, data in iter_providers() if data.get("local_proxy")}

        self.assertEqual(set(modes), {"dnscrypt", "anonymized", "odoh"})
        self.assertEqual(list(DNS_PROVIDERS)[0], "Шифрованные")
        # Без работающего движка 127.0.0.1 — не наш режим.
        self.assertIsNone(find_provider_for_dns(DNS_PROVIDERS, ["127.0.0.1"], ["::1"]))
        self.assertEqual(find_provider_for_dns(DNS_PROVIDERS, [], ["::1"], "odoh"), "ODoH")
        self.assertNotIn("Шифрованные", network_providers())
        self.assertEqual(sum(len(group) for group in network_providers().values()) + 3, len(list(iter_providers())))
        self.assertIsNone(find_provider_by_address("127.0.0.1"))
        self.assertNotIn("127.0.0.1", doh_templates())

    def test_broken_encrypted_mode_is_reported(self) -> None:
        broken = copy.deepcopy(DNS_PROVIDERS)
        broken["Шифрованные"]["ODoH"]["local_proxy"] = "dnscrypt"
        broken["Шифрованные"]["DNSCrypt"]["ipv4"] = ["127.0.0.2"]
        broken["Популярные"]["Cloudflare"]["local_proxy"] = "odoh"

        with patch.object(dns_providers, "DNS_PROVIDERS", broken):
            problems = "\n".join(catalog_problems())

        self.assertIn("ODoH: неверный или повторный режим шифрованного DNS «dnscrypt»", problems)
        self.assertIn("DNSCrypt: у режима шифрованного DNS адреса должны быть 127.0.0.1 и ::1", problems)
        self.assertIn("Cloudflare: неверный или повторный режим", problems)

    def test_doh_name_addresses_come_first_and_are_not_repeated(self) -> None:
        from dns.dns_providers import proxy_upstreams
        from dns.local_proxy_catalog import doh_upstreams

        data = {"doh": "https://geohide.ru/dns-query", "ipv4": ["193.233.112.67", "193.233.112.68"]}

        result = proxy_upstreams(data, ["37.230.192.51", "193.233.112.67"])

        self.assertEqual(len(result), 3)
        self.assertEqual(result[0].stamp, doh_upstreams("https://geohide.ru/dns-query", ["37.230.192.51"])[0].stamp)
        self.assertEqual(proxy_upstreams(data), doh_upstreams(data["doh"], data["ipv4"]))

    def test_tile_picks_its_own_way_to_encrypt(self) -> None:
        """Плитка одна: в Windows 11 шифрует сама система, в Windows 10 — встроенный шифрованный DNS."""
        from dns.dns_providers import proxy_mode_for, proxy_upstreams

        zapret = DNS_PROVIDERS["Для ИИ"]["Zapret DNS"]
        dnscrypt = DNS_PROVIDERS[dns_providers.LOCAL_PROXY_GROUP]["DNSCrypt"]

        self.assertEqual(proxy_mode_for(zapret, doh_supported=True), "")
        self.assertEqual(proxy_mode_for(zapret, doh_supported=False), "doh")
        # По движку на каждый адрес плитки: с 2026-11-03 это адреса Cloudflare перед сервером.
        self.assertEqual([item.name for item in proxy_upstreams(zapret)], [f"doh-{n}" for n in range(1, len(zapret["ipv4"]) + 1)])
        # Плитка-режим всегда идёт через движок, своим режимом.
        self.assertEqual(proxy_mode_for(dnscrypt, doh_supported=True), "dnscrypt")
        self.assertEqual(proxy_mode_for(dnscrypt, doh_supported=False), "dnscrypt")
        # Без шифрованного адреса или без IPv4 через движок не поставить: остаётся обычный путь.
        self.assertEqual(proxy_mode_for({"ipv4": ["9.9.9.9"]}, doh_supported=False), "")
        self.assertEqual(proxy_mode_for({"ipv6": ["2620:fe::fe"], "doh": "https://dns.quad9.net/dns-query"}, doh_supported=False), "")
        # Каждый сервер списка с шифрованным адресом в Windows 10 идёт через движок.
        for group, name, data in iter_providers():
            if data.get("doh"):
                with self.subTest(name=name):
                    self.assertEqual(proxy_mode_for(data, doh_supported=False), "doh")

    def test_blocked_and_at_risk_marks(self) -> None:
        marks = {name: data.get("status", "") for _group, name, data in iter_providers()}

        self.assertEqual(marks["Cloudflare"], STATUS_BLOCKED)
        self.assertEqual(marks["Google DNS"], STATUS_BLOCKED)
        self.assertEqual(marks["AdGuard"], STATUS_AT_RISK)
        self.assertEqual(marks["OpenDNS"], STATUS_AT_RISK)
        self.assertEqual(marks["Quad9"], "")

    def test_servers_without_plain_dns_are_marked_and_must_have_doh(self) -> None:
        """Wikimedia, DNS-AI и Zapret DNS (за Cloudflare с 2026-11-03) порт 53 не открывают: только шифрованный запрос."""
        marked = {name for _group, name, data in iter_providers() if is_encrypted_only(data)}

        self.assertEqual(marked, {"Wikimedia DNS", "DNS-AI", "Zapret DNS"})
        self.assertIn("Wikimedia DNS", DNS_PROVIDERS["Малоизвестные"])
        self.assertIn("DNS-AI", DNS_PROVIDERS["Для ИИ"])

        broken = copy.deepcopy(DNS_PROVIDERS)
        del broken["Для ИИ"]["DNS-AI"]["doh"]
        with patch.object(dns_providers, "DNS_PROVIDERS", broken):
            self.assertIn("DNS-AI: сервер только с шифрованием должен иметь адрес DoH", catalog_problems())

    def test_dead_servers_are_gone_and_xbox_addresses_lead_to_dns_ai(self) -> None:
        names = {name for _group, name, _data in iter_providers()}

        for gone in ("Xbox DNS", "Xbox DNS v2", "Xbox DNS (old)"):
            self.assertNotIn(gone, names)
        for dead in ("176.99.11.77", "80.78.247.254", "95.216.204.218", "80.253.249.40", "111.88.96.54", "87.228.47.200"):
            self.assertIsNone(find_provider_by_address(dead), dead)
        for current in ("111.88.96.54", "111.88.96.55", "87.228.47.200", "87.228.47.201", "2a00:ab00:1233:26::50"):
            self.assertIn(current, dns_providers.OUTDATED_DNS_ADDRESS_REPLACEMENTS)
        # Замены ведут только на адреса, которые есть в списке, и не на мёртвые.
        for old, new in dns_providers.OUTDATED_DNS_ADDRESS_REPLACEMENTS.items():
            with self.subTest(old=old):
                self.assertIsNone(find_provider_by_address(old))
                # Умерший адрес Comss DNS ведёт на его же живой; остальные — на серверы для ИИ.
                expected = {"Comss DNS"} if old == "83.220.169.155" else {"DNS-AI", "Zapret DNS"}
                self.assertIn(find_provider_by_address(new)[1], expected)
                # Адрес IPv4 меняется на IPv4, IPv6 — на IPv6: они лежат в разных списках адаптера.
                self.assertEqual(":" in old, ":" in new)
        self.assertNotIn("87.228.47.200", doh_templates())
        # Адреса своего Zapret DNS — только в config.zapret_dns: плитка берёт их оттуда.
        self.assertEqual(find_provider_by_address(zapret_dns.IPV4[0])[1], "Zapret DNS")
        self.assertEqual(dns_providers.zapret_dns_provider()["doh"], zapret_dns.DOH_URL)
        for former in zapret_dns.FORMER_IPV4 + zapret_dns.FORMER_IPV6:
            self.assertIsNone(find_provider_by_address(former), former)
            self.assertNotIn(former, dns_providers.OUTDATED_DNS_ADDRESS_REPLACEMENTS)

    def test_comss_no_longer_promises_ai_sites(self) -> None:
        """Comss DNS с декабря 2026 года не открывает сайты ИИ (так пишет он сам): остался фильтр рекламы."""
        self.assertNotIn("Comss DNS", DNS_PROVIDERS["Для ИИ"])
        self.assertEqual(DNS_PROVIDERS["Безопасные"]["Comss DNS"]["desc"], "Без рекламы")
        self.assertNotIn("83.220.169.155", DNS_PROVIDERS["Безопасные"]["Comss DNS"]["ipv4"])

    def test_dns_sb_is_not_among_popular_servers(self) -> None:
        self.assertNotIn("Dns.SB", DNS_PROVIDERS["Популярные"])
        self.assertIn("Dns.SB", DNS_PROVIDERS["Малоизвестные"])

    def test_server_is_found_by_any_of_its_addresses(self) -> None:
        self.assertEqual(find_provider_by_address("8.8.4.4")[:2], ("Популярные", "Google DNS"))
        self.assertEqual(find_provider_by_address("2620:FE::FE")[1], "Quad9")
        self.assertIsNone(find_provider_by_address("192.0.2.1"))
        self.assertIsNone(find_provider_by_address(""))

    def test_doh_template_covers_backup_and_ipv6_addresses(self) -> None:
        templates = doh_templates()

        self.assertEqual(templates["77.88.8.1"], "https://common.dot.dns.yandex.net/dns-query")
        self.assertEqual(templates["2a13:1001::86:54:11:200"], "https://unfiltered.joindns4.eu/dns-query")
        self.assertNotIn("84.200.69.80", templates)
        # Серверу только с шифрованием шаблон нужен на каждом адресе: без шаблона
        # Windows спросит адрес обычным DNS, а там никто не отвечает.
        for address in ("192.144.59.14", "186.246.49.127", "2a0d:8480:0:67c::14", "2a0a:2b41:0:500d::53"):
            self.assertEqual(templates[address], "https://dns.dns-ai.ru/dns-query")
        self.assertEqual(templates["2001:67c:930::1"], "https://wikimedia-dns.org/dns-query")

    def test_adguard_doh_uses_its_current_name(self) -> None:
        """Старое имя dns.adguard.com при проверке с Windows 2026-10-08 на DoH не отвечало."""
        templates = doh_templates()

        self.assertEqual(templates["94.140.14.14"], "https://dns.adguard-dns.com/dns-query")
        self.assertEqual(templates["2a10:50c0::ad2:ff"], "https://dns.adguard-dns.com/dns-query")


if __name__ == "__main__":
    unittest.main()
