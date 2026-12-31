"""Свежие посредники профиля hosts — у DNS-сервера самого профиля (hosts.profile_dns)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from hosts import profile_dns
from utils.dns_wire import TYPE_A


def _answer(values=(), answered=True, rcode=0):
    return SimpleNamespace(answered=answered, rcode=rcode if answered else None, values=lambda _rtype: list(values))


class ProfileDnsTests(unittest.TestCase):
    def setUp(self) -> None:
        profile_dns._found.clear()

    def test_every_profile_server_is_in_the_dns_list_with_a_doh_template(self) -> None:
        for profile_id in profile_dns.PROFILE_SERVERS:
            with self.subTest(profile=profile_id):
                self.assertIsNotNone(profile_dns._server(profile_id))

    def test_profile_without_a_server_is_not_asked(self) -> None:
        self.assertIsNone(profile_dns.ask_profile("xbox_dns", "chatgpt.com", query=lambda *a, **k: self.fail("спрашивать некого")))
        self.assertFalse(profile_dns.has_server("xbox_dns"))
        self.assertTrue(profile_dns.has_server("comss_dns"))
        # Профиль Malw.link (каталог 2026.11.21.1) тоже спрашивает свежие ответы у своего сервера.
        self.assertTrue(profile_dns.has_server("malw_link"))

    def test_the_doh_name_goes_to_tls_and_its_own_address_is_asked_too(self) -> None:
        asked: list[tuple] = []

        def query(address, host, rtype, *, tls_host, port, path, timeout_s):
            asked.append((address, host, rtype, tls_host, path))
            return _answer(["157.22.178.170", "206.223.246.75"], answered=address == "195.133.25.16")

        found = profile_dns.ask_profile("comss_dns", "chatgpt.com", query=query, host_addresses=lambda _name: ["195.133.25.16"])

        self.assertEqual(found, ["157.22.178.170", "206.223.246.75"])
        self.assertEqual({item[1:] for item in asked}, {("chatgpt.com", TYPE_A, "dns.comss.one", "/dns-query")})
        self.assertEqual(asked[-1][0], "195.133.25.16")

    def test_next_address_is_tried_when_one_is_silent(self) -> None:
        def query(address, host, rtype, **_kwargs):
            if address == "10.0.0.1":
                raise OSError("timed out")
            return _answer(["7.7.7.1"])

        found = profile_dns.ask_profile("geohide", "gemini.google.com", query=query, host_addresses=lambda _name: ["10.0.0.1"])

        self.assertEqual(found, ["7.7.7.1"])

    def test_an_error_of_the_server_is_no_news_about_the_name(self) -> None:
        """SERVFAIL читался как «у имени больше нет адресов»: рабочие посредники уходили из hosts (22.0.1.149–152)."""
        for rcode, expected in ((2, None), (5, None), (0, []), (3, [])):
            def query(_address, host, *_args, rcode=rcode, **_kwargs):
                return _answer(["1.2.3.4"]) if host == "first.example" else _answer(rcode=rcode)

            self.assertEqual(profile_dns.ask_profile("dns_ai", "first.example", query=query, host_addresses=lambda _name: []), ["1.2.3.4"])
            self.assertEqual(profile_dns.ask_profile("dns_ai", "chatgpt.com", query=query, host_addresses=lambda _name: []), expected, rcode)

    def test_silent_server_gives_no_answer_rather_than_an_empty_one(self) -> None:
        found = profile_dns.ask_profile(
            "dns_ai", "chatgpt.com", query=lambda *a, **k: _answer(answered=False), host_addresses=lambda _name: []
        )
        self.assertIsNone(found)


if __name__ == "__main__":
    unittest.main()
