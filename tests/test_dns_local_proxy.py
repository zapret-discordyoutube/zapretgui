from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from dns import local_proxy
from dns import local_proxy_catalog as catalog
from dns.local_proxy_config import build_config, read_mode


class FakeSystem:
    """Windows для тестов: служба, порт 53 и ответы движка — в памяти."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.exe = root / "exe" / "dnscrypt-proxy.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"engine v1")
        self.state = ""
        self.image_path = ""
        self.port_free = True
        self.ipv6 = True
        self.config_ok = True
        self.create_ok = True
        self.start_ok = True
        self.granted = None
        # Отвечает ли запущенный движок; список — ответы по очереди запусков.
        self.answers_after_start = [True]
        # Что движок допишет в свой журнал при запуске (так он говорит, что серверов нет).
        self.log_on_start = ""
        self._answering = False
        self.calls: list[str] = []
        self.slept = 0.0

    def work_dir(self) -> Path:
        return self.root / "user" / "dnscrypt"

    def shipped_exe(self) -> Path:
        return self.exe

    def service_state(self, name: str) -> str:
        return self.state

    def service_image_path(self, name: str) -> str:
        return self.image_path

    def create_service(self, name, command, *, display_name, description):
        self.calls.append("create")
        if not self.create_ok:
            return False, "Отказано в доступе"
        self.state, self.image_path = "stopped", command
        return True, ""

    def start_service(self, name: str):
        self.calls.append("start")
        if not self.start_ok:
            return False, "Отказано в доступе."
        self.state = "running"
        self._answering = self.answers_after_start.pop(0) if self.answers_after_start else True
        if self.log_on_start:
            log_path = self.work_dir() / local_proxy.LOG_NAME
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(self.log_on_start)
        return True, ""

    def grant_service_access(self, folder: Path) -> None:
        self.granted = folder

    def stop_service(self, name: str) -> bool:
        self.calls.append("stop")
        self.state, self._answering = "stopped", False
        return True

    def delete_service(self, name: str) -> bool:
        self.calls.append("delete")
        self.state, self.image_path = "", ""
        return True

    def ipv6_loopback_available(self) -> bool:
        return self.ipv6

    def port_53_free(self, *, ipv6: bool) -> bool:
        return self.port_free and self.state != "running"

    def check_config(self, exe: Path, config: Path):
        self.calls.append("check")
        return (True, "") if self.config_ok else (False, "bad stamp")

    def answers(self, address: str) -> bool:
        return self._answering

    def sleep(self, seconds: float) -> None:
        self.slept += seconds


class LocalProxyConfigTests(unittest.TestCase):
    def test_config_names_its_mode_and_lists_every_server_by_stamp(self) -> None:
        # У режима DoH своих серверов нет: их даёт плитка, см. тесты ниже.
        for mode in (item for item in catalog.MODES if item != catalog.MODE_DOH):
            with self.subTest(mode=mode):
                text = build_config(mode, log_path=r"C:\Zapret\Dev\user\dnscrypt\dnscrypt-proxy.log", listen_ipv6=True)

                self.assertEqual(read_mode(text), mode)
                self.assertIn("listen_addresses = ['127.0.0.1:53', '[::1]:53']", text)
                self.assertIn(r"log_file = 'C:\Zapret\Dev\user\dnscrypt\dnscrypt-proxy.log'", text)
                for item in (*catalog.servers(mode), *catalog.relays(mode)):
                    self.assertIn(f"[static.'{item.name}']", text)
                    self.assertIn(f"stamp = '{item.stamp}'", text)
                # Списки из сети движок не скачивает.
                self.assertNotIn("[sources", text)

    def test_doh_stamp_carries_address_name_and_path(self) -> None:
        # Сверено с движком на Windows 2026-10-13: с этим штампом dnscrypt-proxy ответил «[doh-1] OK (DoH)».
        self.assertEqual(
            catalog.doh_stamp("83.217.211.149", "dns.zapret.moe", dnssec=True),
            "sdns://AgEAAAAAAAAADjgzLjIxNy4yMTEuMTQ5AA5kbnMuemFwcmV0Lm1vZQovZG5zLXF1ZXJ5",
        )
        other_port = catalog.doh_stamp("193.233.112.67", "dns.geohide.ru", port=444)
        self.assertNotEqual(other_port, catalog.doh_stamp("193.233.112.67", "dns.geohide.ru"))

    def test_doh_servers_of_a_tile_are_built_from_its_template_and_ipv4_addresses(self) -> None:
        servers = catalog.doh_upstreams(
            "https://cloudflare-dns.com/dns-query", ["1.1.1.1", "1.0.0.1", "2606:4700:4700::1111", "мусор"], dnssec=True
        )

        # Движок ходит по IPv4: адрес IPv6 и мусор пропущены, на каждый адрес — свой сервер.
        self.assertEqual([item.name for item in servers], ["doh-1", "doh-2"])
        self.assertEqual(servers[0].stamp, catalog.doh_stamp("1.1.1.1", "cloudflare-dns.com", dnssec=True))
        self.assertEqual(catalog.doh_upstreams("", ["1.1.1.1"]), ())
        self.assertEqual(catalog.doh_upstreams("http://plain.example/dns-query", ["1.1.1.1"]), ())
        self.assertEqual(catalog.doh_upstreams("https://only-v6.example/dns-query", ["2606:4700:4700::1111"]), ())

    def test_doh_mode_names_the_tile_and_can_be_started_again_from_its_own_file(self) -> None:
        from dns.local_proxy_config import read_server, read_upstreams

        servers = catalog.doh_upstreams("https://dns.zapret.moe/dns-query", ["83.217.211.149"], dnssec=True)
        text = build_config("doh", log_path="x", listen_ipv6=False, upstreams=servers, server_name="Zapret DNS")

        self.assertEqual((read_mode(text), read_server(text)), ("doh", "Zapret DNS"))
        self.assertIn("doh_servers = true", text)
        self.assertIn("dnscrypt_servers = false", text)
        self.assertNotIn("[anonymized_dns]", text)
        self.assertEqual([(item.name, item.stamp) for item in read_upstreams(text)], [("doh-1", servers[0].stamp)])
        # У остальных режимов обычный DoH выключен, названия плитки нет.
        plain = build_config("dnscrypt", log_path="x", listen_ipv6=False)
        self.assertIn("doh_servers = false", plain)
        self.assertEqual(read_server(plain), "")
        with self.assertRaises(ValueError):
            build_config("doh", log_path="x", listen_ipv6=False)

    def test_only_odoh_mode_turns_odoh_servers_on(self) -> None:
        self.assertIn("odoh_servers = true", build_config("odoh", log_path="x", listen_ipv6=False))
        self.assertIn("dnscrypt_servers = false", build_config("odoh", log_path="x", listen_ipv6=False))
        plain = build_config("dnscrypt", log_path="x", listen_ipv6=False)
        self.assertIn("odoh_servers = false", plain)
        self.assertNotIn("[anonymized_dns]", plain)
        self.assertIn("listen_addresses = ['127.0.0.1:53']\n", plain)

    def test_relay_never_belongs_to_the_owner_of_the_server(self) -> None:
        for mode in (catalog.MODE_ANONYMIZED, catalog.MODE_ODOH):
            owners = {item.name: item.operator for item in (*catalog.servers(mode), *catalog.relays(mode))}
            routes = catalog.routes(mode)
            self.assertEqual({server for server, _via in routes}, {item.name for item in catalog.servers(mode)})
            for server, via in routes:
                with self.subTest(mode=mode, server=server):
                    self.assertTrue(via)
                    self.assertNotIn(owners[server], {owners[relay] for relay in via})

    def test_anonymized_mode_leaves_out_servers_that_refuse_relays(self) -> None:
        names = {item.name for item in catalog.servers(catalog.MODE_ANONYMIZED)}

        self.assertNotIn("quad9-dnscrypt-ip4-nofilter-pri", names)
        self.assertIn("quad9-dnscrypt-ip4-nofilter-pri", {item.name for item in catalog.servers(catalog.MODE_DNSCRYPT)})

    def test_every_stamp_is_unique_and_well_formed(self) -> None:
        items = (*catalog.DNSCRYPT_SERVERS, *catalog.DNSCRYPT_RELAYS, *catalog.ODOH_SERVERS, *catalog.ODOH_RELAYS)

        self.assertEqual(len({item.name for item in items}), len(items))
        self.assertEqual(len({item.stamp for item in items}), len(items))
        for item in items:
            self.assertRegex(item.stamp, r"^sdns://[A-Za-z0-9_-]+$")

    def test_mode_is_read_only_from_a_proper_first_line(self) -> None:
        self.assertEqual(read_mode(""), "")
        self.assertEqual(read_mode("listen_addresses = []\n# zapret-mode: odoh"), "")
        self.assertEqual(read_mode("# zapret-mode: чужой\n"), "")


class LocalProxyTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.system = FakeSystem(Path(folder.name))

    def _config(self) -> Path:
        return self.system.work_dir() / "dnscrypt-proxy.toml"

    def test_start_copies_engine_creates_service_and_waits_for_an_answer(self) -> None:
        result = local_proxy.start("dnscrypt", system=self.system)

        self.assertTrue(result.success)
        self.assertTrue(result.listen_ipv6)
        self.assertEqual(self.system.calls, ["check", "create", "start"])
        self.assertEqual((self.system.work_dir() / "dnscrypt-proxy.exe").read_bytes(), b"engine v1")
        self.assertEqual(
            self.system.image_path,
            f'"{self.system.work_dir() / "dnscrypt-proxy.exe"}" -config "{self._config()}"',
        )
        self.assertEqual(local_proxy.active_mode(system=self.system), "dnscrypt")
        self.assertEqual(self.system.granted, self.system.work_dir())

    def test_service_that_windows_refuses_to_start_reports_the_reason(self) -> None:
        self.system.start_ok = False

        result = local_proxy.start("dnscrypt", system=self.system)

        self.assertFalse(result.success)
        self.assertIn("не запустилась: Отказано в доступе.", result.message)
        self.assertEqual(self.system.state, "")
        self.assertEqual(self.system.slept, 0.0)

    def test_no_ipv6_loopback_means_no_ipv6_listener(self) -> None:
        self.system.ipv6 = False

        result = local_proxy.start("odoh", system=self.system)

        self.assertTrue(result.success)
        self.assertFalse(result.listen_ipv6)
        self.assertNotIn("[::1]", self._config().read_text(encoding="utf-8"))

    def test_busy_port_53_stops_before_anything_is_installed(self) -> None:
        self.system.port_free = False

        result = local_proxy.start("dnscrypt", system=self.system)

        self.assertFalse(result.success)
        self.assertIn("Порт 53", result.message)
        self.assertEqual(self.system.calls, [])
        self.assertFalse(self._config().exists())

    def test_engine_that_never_answers_is_removed_again(self) -> None:
        self.system.answers_after_start = [False]

        result = local_proxy.start("anonymized", system=self.system)

        self.assertFalse(result.success)
        self.assertIn("DNS на адаптерах не менялся", result.message)
        self.assertEqual(self.system.state, "")
        self.assertFalse(self._config().exists())
        self.assertGreaterEqual(self.system.slept, local_proxy.START_TIMEOUT_S)
        self.assertEqual(local_proxy.active_mode(system=self.system), "")

    # Так dnscrypt-proxy 2.1.18 запускался с серверами GeoHide на win10 2026-11-01.
    NO_SERVERS_LOG = (
        "[2026-11-01 12:35:00] [ERROR] [doh-2] may be a lying resolver -- skipping\n"
        "[2026-11-01 12:35:00] [NOTICE] dnscrypt-proxy is waiting for at least one server to be reachable\n"
    )

    def test_engine_that_says_no_server_works_is_not_waited_for(self) -> None:
        self.system.answers_after_start = [False]
        self.system.log_on_start = self.NO_SERVERS_LOG

        result = local_proxy.start("anonymized", system=self.system)

        self.assertFalse(result.success)
        self.assertLess(self.system.slept, 1.0)
        # Причина словами, а не строки журнала движка.
        self.assertIn("(сервер отвечает не так, как ждёт шифрованный DNS)", result.message)
        self.assertNotIn("[ERROR]", result.message)
        self.assertTrue(result.no_server)
        self.assertEqual(self.system.state, "")

    def test_the_reason_is_not_hidden_by_the_long_question(self) -> None:
        # auto reports 2026-12-26: 23 people, and every message ended inside "dns-query?dns=yv4BAA…"
        waiting = "[2026-12-26 06:39:51] [NOTICE] dnscrypt-proxy is waiting for at least one server to be reachable\n"
        question = '[2026-12-26 06:39:49] [ERROR] Get "https://dns.zapret.moe/dns-query?dns=' + "yv4BAA" * 60 + '": '
        for error, words in (("context deadline exceeded (Client.Timeout exceeded)", "(сервер молчит)"), ("EOF", "обрывают"),
                             ("something new", "something new")):
            with self.subTest(error):
                self.system.answers_after_start = [False]
                self.system.log_on_start = "[2026-12-26 06:39:39] [NOTICE] Hot reload is disabled\n" + question + error + "\n" + waiting
                result = local_proxy.start("anonymized", system=self.system)
                self.assertIn(words, result.message)
                self.assertNotIn("yv4BAA", result.message)

    def test_a_silent_server_is_counted_and_is_no_warning(self) -> None:
        from dns import runtime
        from reports import features

        sent, lines = [], []
        silent = local_proxy.LocalProxyResult(False, "Шифрованный DNS не ответил (сервер молчит): серверы недоступны.", no_server=True)
        broken = local_proxy.LocalProxyResult(False, "Не удалось создать службу Windows")
        with patch.object(features, "_submit", lambda *args, **fields: sent.append((args, fields))), patch.object(
            runtime, "log", lambda text, level="INFO": lines.append(level)
        ):
            for result, name in ((silent, "Quad9"), (silent, "Мой домашний"), (broken, "Quad9")):
                with patch.object(local_proxy, "start", return_value=result):
                    runtime.start_local_proxy("doh", server_name=name)
        self.assertEqual(lines, ["INFO", "INFO", "WARNING"])
        self.assertEqual([args[2] for args, _ in sent], ["silent", "silent", "fail"])
        self.assertEqual([fields["server"] for _, fields in sent], ["Quad9", "custom", "Quad9"])
        self.assertEqual(sent[0][1]["reason"], "сервер молчит")

    def test_old_no_server_lines_of_a_previous_run_do_not_stop_a_good_start(self) -> None:
        log_path = self.system.work_dir() / local_proxy.LOG_NAME
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(self.NO_SERVERS_LOG, encoding="utf-8")
        answers = iter([False, False, True])
        self.system.answers = lambda _address: next(answers)

        result = local_proxy.start("anonymized", system=self.system)

        self.assertTrue(result.success)
        self.assertEqual(self.system.slept, 2 * local_proxy._POLL_S)

    def test_slow_silent_probes_count_towards_the_wait(self) -> None:
        """Каждая проверка ответа идёт до 1,5 с: одни паузы по 0,5 с давали ~100 с вместо 25 (win10, 2026-11-17)."""
        clock = [0.0]
        calls = [0]

        def silent_probe(_address) -> bool:
            calls[0] += 1
            clock[0] += 1.5
            return False

        self.system.answers = silent_probe
        with patch.object(local_proxy.time, "monotonic", lambda: clock[0]):
            result = local_proxy.start("anonymized", system=self.system)

        self.assertFalse(result.success)
        self.assertLessEqual(calls[0], 20)

    def test_no_server_line_is_seen_when_the_engine_restarts_its_log_shorter(self) -> None:
        """Движок начал журнал заново: он короче прежнего, и срез по старой длине терял его строки."""
        log_path = self.system.work_dir() / local_proxy.LOG_NAME
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("старая строка прошлого запуска\n" * 50, encoding="utf-8")
        self.system.answers_after_start = [False]
        original_start = self.system.start_service

        def restart_log_then_start(name):
            result = original_start(name)
            log_path.write_text(self.NO_SERVERS_LOG, encoding="utf-8")
            return result

        self.system.start_service = restart_log_then_start

        result = local_proxy.start("anonymized", system=self.system)

        self.assertFalse(result.success)
        self.assertLess(self.system.slept, 1.0)

    def test_failed_switch_brings_the_previous_mode_back(self) -> None:
        self.assertTrue(local_proxy.start("dnscrypt", system=self.system).success)
        self.system.answers_after_start = [False, True]

        result = local_proxy.start("odoh", system=self.system)

        self.assertFalse(result.success)
        # Интернет пользователя уже шёл через движок: прежний режим снова работает.
        self.assertEqual(self.system.state, "running")
        self.assertEqual(local_proxy.active_mode(system=self.system), "dnscrypt")
        self.assertTrue(self.system.answers("127.0.0.1"))

    def test_rejected_config_and_refused_service_are_reported(self) -> None:
        self.system.config_ok = False
        result = local_proxy.start("dnscrypt", system=self.system)
        self.assertFalse(result.success)
        self.assertIn("не принял настройки", result.message)
        self.assertEqual(self.system.state, "")

        self.system.config_ok, self.system.create_ok = True, False
        result = local_proxy.start("dnscrypt", system=self.system)
        self.assertFalse(result.success)
        self.assertIn("Отказано в доступе", result.message)

    def test_missing_engine_and_unknown_mode_are_refused(self) -> None:
        self.assertFalse(local_proxy.start("doh", system=self.system).success)
        self.system.exe.unlink()

        result = local_proxy.start("dnscrypt", system=self.system)

        self.assertFalse(result.success)
        self.assertIn("dnscrypt-proxy.exe", result.message)

    def test_switching_mode_reuses_the_service(self) -> None:
        local_proxy.start("dnscrypt", system=self.system)
        self.system.calls.clear()

        self.assertTrue(local_proxy.start("anonymized", system=self.system).success)

        self.assertEqual(self.system.calls, ["stop", "check", "start"])
        self.assertEqual(local_proxy.active_mode(system=self.system), "anonymized")

    def test_doh_mode_needs_the_servers_of_a_tile_and_remembers_its_name(self) -> None:
        self.assertFalse(local_proxy.start("doh", system=self.system).success)
        self.assertEqual(self.system.service_state(local_proxy.SERVICE_NAME), "")

        servers = catalog.doh_upstreams("https://dns.zapret.moe/dns-query", ["83.217.211.149"])
        result = local_proxy.start("doh", upstreams=servers, server_name="Zapret DNS", system=self.system)

        self.assertTrue(result.success, result.message)
        self.assertEqual(local_proxy.active_mode(self.system), "doh")
        self.assertEqual(local_proxy.active_server(self.system), "Zapret DNS")

    def test_repair_restarts_doh_mode_with_the_same_servers(self) -> None:
        servers = catalog.doh_upstreams("https://dns.zapret.moe/dns-query", ["83.217.211.149"])
        local_proxy.start("doh", upstreams=servers, server_name="Zapret DNS", system=self.system)
        self.system.stop_service(local_proxy.SERVICE_NAME)

        summary = local_proxy.repair(["127.0.0.1"], system=self.system)

        self.assertIn("поднят заново", summary)
        self.assertEqual(local_proxy.active_server(self.system), "Zapret DNS")
        config = (self.system.work_dir() / local_proxy.CONFIG_NAME).read_text(encoding="utf-8")
        self.assertIn(servers[0].stamp, config)

    def test_stop_if_unused_keeps_engine_while_an_adapter_points_at_it(self) -> None:
        local_proxy.start("dnscrypt", system=self.system)

        self.assertFalse(local_proxy.stop_if_unused(["9.9.9.9", "::1"], system=self.system))
        self.assertEqual(self.system.state, "running")

        self.assertTrue(local_proxy.stop_if_unused(["9.9.9.9"], system=self.system))
        self.assertEqual(self.system.state, "")
        self.assertFalse(self._config().exists())
        self.assertFalse(local_proxy.stop_if_unused([], system=self.system))

    def test_repair_restarts_a_stopped_engine_and_updates_an_old_one(self) -> None:
        local_proxy.start("dnscrypt", system=self.system)
        self.assertEqual(local_proxy.repair(["127.0.0.1"], system=self.system), "")

        self.system.stop_service(local_proxy.SERVICE_NAME)
        self.assertIn("поднят заново", local_proxy.repair(["127.0.0.1"], system=self.system))
        self.assertEqual(self.system.state, "running")

        # Программа обновилась и принесла новый движок.
        self.system.exe.write_bytes(b"engine v2!")
        self.assertIn("поднят заново", local_proxy.repair(["127.0.0.1"], system=self.system))
        self.assertEqual((self.system.work_dir() / "dnscrypt-proxy.exe").read_bytes(), b"engine v2!")

    def test_repair_removes_a_service_nobody_uses_and_ignores_foreign_local_dns(self) -> None:
        local_proxy.start("dnscrypt", system=self.system)
        self.assertIn("служба убрана", local_proxy.repair(["8.8.8.8"], system=self.system))
        self.assertEqual(self.system.state, "")

        # 127.0.0.1 на адаптере без наших настроек — чужой локальный DNS: не трогаем.
        self.system.calls.clear()
        self.assertEqual(local_proxy.repair(["127.0.0.1"], system=self.system), "")
        self.assertEqual(self.system.calls, [])


class LocalProxyApplyWorkerTests(unittest.TestCase):
    """Порядок действий при выборе плитки: сначала движок, потом адаптеры."""

    def _worker(self, *, action="provider", data=None, started=None):
        from dns.apply_choice import DnsApply
        from dns.state import DnsCommandResult

        self.log: list = []

        def apply_dns(adapters, ipv4, ipv6):
            self.log.append(("apply", list(ipv4), list(ipv6)))
            return DnsCommandResult(success=True, affected_count=len(adapters), total_count=len(adapters))

        def start_local_proxy(mode):
            self.log.append(("start", mode))
            return started

        return DnsApply(
            action=action,
            adapters=["{guid}"],
            name="DNSCrypt",
            data=data or {},
            ipv6_available=True,
            apply_dns=apply_dns,
            reset_to_auto=lambda adapters: apply_dns(adapters, [], []),
            load_state=lambda: "state",
            start_local_proxy=start_local_proxy,
            stop_local_proxy_if_unused=lambda: self.log.append(("stop_if_unused",)),
            lookup_doh_name=lambda _host: [],
            engine_rejects=lambda _doh, _addresses: False,
        )

    def test_engine_answers_first_and_only_then_adapters_get_the_local_address(self) -> None:
        from dns.state import DnsCommandResult

        data = {"ipv4": ["127.0.0.1"], "ipv6": ["::1"], "local_proxy": "dnscrypt"}
        result = self._worker(data=data, started=DnsCommandResult(success=True, listen_ipv6=True)).execute()

        self.assertEqual(self.log, [("start", "dnscrypt"), ("apply", ["127.0.0.1"], ["::1"])])
        self.assertEqual(result["plan"].success_count, 1)

    def test_engine_without_ipv6_listener_leaves_ipv6_dns_automatic(self) -> None:
        from dns.state import DnsCommandResult

        data = {"ipv4": ["127.0.0.1"], "ipv6": ["::1"], "local_proxy": "odoh"}
        self._worker(data=data, started=DnsCommandResult(success=True, listen_ipv6=False)).execute()

        self.assertEqual(self.log, [("start", "odoh"), ("apply", ["127.0.0.1"], [])])

    def test_engine_nobody_got_is_removed_when_no_adapter_took_the_local_address(self) -> None:
        from dns.state import DnsCommandResult

        data = {"ipv4": ["127.0.0.1"], "ipv6": ["::1"], "local_proxy": "dnscrypt"}
        worker = self._worker(data=data, started=DnsCommandResult(success=True, listen_ipv6=True))
        worker._apply_dns = lambda adapters, ipv4, ipv6: DnsCommandResult(success=False, affected_count=0, total_count=1)

        worker.execute()

        self.assertIn(("stop_if_unused",), self.log)

    def test_engine_that_adapters_use_is_not_asked_to_stop(self) -> None:
        from dns.state import DnsCommandResult

        data = {"ipv4": ["127.0.0.1"], "ipv6": ["::1"], "local_proxy": "dnscrypt"}
        self._worker(data=data, started=DnsCommandResult(success=True, listen_ipv6=True)).execute()

        self.assertNotIn(("stop_if_unused",), self.log)

    def test_silent_engine_leaves_adapters_untouched(self) -> None:
        from dns.state import DnsCommandResult

        data = {"ipv4": ["127.0.0.1"], "ipv6": ["::1"], "local_proxy": "dnscrypt"}
        result = self._worker(data=data, started=DnsCommandResult(success=False, message="Порт 53 занят")).execute()

        self.assertEqual(self.log, [("start", "dnscrypt")])
        self.assertFalse(result["plan"].valid)
        self.assertEqual(result["plan"].log_message, "Порт 53 занят")

    def _smart_worker(self, *, data, started):
        """Обычная плитка на Windows, которая сама шифровать DNS не умеет: её ставит движок в режиме DoH."""
        worker = self._worker(data=data, started=started)
        worker._name = "Zapret DNS"
        worker._proxy_mode = "doh"
        calls = self.log

        def start_local_proxy(mode, *, upstreams=(), server_name=""):
            calls.append(("start", mode, server_name, len(upstreams)))
            return started

        worker._start_local_proxy = start_local_proxy
        return worker

    ZAPRET = {"ipv4": ["83.217.211.149"], "ipv6": ["2a03:afc0:9::235d"], "doh": "https://dns.zapret.moe/dns-query", "dnssec": True}

    def test_ordinary_tile_goes_through_the_engine_where_windows_cannot_encrypt(self) -> None:
        from dns.state import DnsCommandResult

        result = self._smart_worker(data=self.ZAPRET, started=DnsCommandResult(success=True, listen_ipv6=True)).execute()

        # Адаптер получает адрес движка, а не сервера; службу движка после этого не убирают.
        self.assertEqual(self.log, [("start", "doh", "Zapret DNS", 1), ("apply", ["127.0.0.1"], ["::1"])])
        self.assertFalse(result["plan"].doh_closed)

    def test_engine_also_gets_the_addresses_of_the_doh_name(self) -> None:
        """У GeoHide DoH отвечает только по адресу имени, а не по адресам обычного DNS (проверено 2026-11-17)."""
        from dns.state import DnsCommandResult

        worker = self._smart_worker(data=self.ZAPRET, started=DnsCommandResult(success=True, listen_ipv6=True))
        asked: list[str] = []
        worker._lookup_doh_name = lambda host: asked.append(host) or ["198.51.100.7", "2001:db8::1"]

        worker.execute()

        self.assertEqual(asked, ["dns.zapret.moe"])
        # Адрес имени (IPv4) и адрес плитки; IPv6 движок не получает.
        self.assertEqual(self.log[0], ("start", "doh", "Zapret DNS", 2))

    def test_ordinary_tile_falls_back_to_plain_addresses_and_says_so(self) -> None:
        from dns.state import DnsCommandResult

        result = self._smart_worker(
            data=self.ZAPRET, started=DnsCommandResult(success=False, message="Шифрованный DNS не ответил")
        ).execute()

        self.assertEqual(
            self.log,
            [("start", "doh", "Zapret DNS", 1), ("apply", ["83.217.211.149"], ["2a03:afc0:9::235d"]), ("stop_if_unused",)],
        )
        # Тот же признак, по которому страница пишет «DNS поставлен без шифрования».
        self.assertTrue(result["plan"].doh_closed)

    def test_server_the_engine_refuses_by_its_answer_is_named_as_such(self) -> None:
        """Malw.link и GeoHide (win10, 2026-11-22): сеть открыта, но на пробный вопрос движка ответ не «имени нет»."""
        from dns.state import DnsCommandResult

        worker = self._smart_worker(data=self.ZAPRET, started=DnsCommandResult(success=False, message="lying resolver"))
        asked: list = []
        worker._engine_rejects = lambda doh, addresses: asked.append((doh, list(addresses))) or True

        result = worker.execute()

        self.assertEqual(asked, [("https://dns.zapret.moe/dns-query", ["83.217.211.149"])])
        self.assertTrue(result["plan"].doh_closed)
        self.assertTrue(result["plan"].engine_refused)

    def test_closed_network_is_not_blamed_on_the_server_answer(self) -> None:
        from dns.state import DnsCommandResult

        result = self._smart_worker(data=self.ZAPRET, started=DnsCommandResult(success=False, message="нет ответа")).execute()

        self.assertTrue(result["plan"].doh_closed)
        self.assertFalse(result["plan"].engine_refused)

    def test_encrypted_only_tile_is_never_set_by_plain_address(self) -> None:
        from dns.state import DnsCommandResult

        data = {**self.ZAPRET, "encrypted_only": True}
        result = self._smart_worker(data=data, started=DnsCommandResult(success=False, message="не ответил")).execute()

        self.assertEqual(self.log, [("start", "doh", "Zapret DNS", 1)])
        self.assertFalse(result["plan"].valid)

    def test_ordinary_dns_and_automatic_dns_release_the_engine(self) -> None:
        self._worker(data={"ipv4": ["9.9.9.9"], "ipv6": []}).execute()
        self.assertEqual(self.log, [("apply", ["9.9.9.9"], []), ("stop_if_unused",)])

        self._worker(action="auto").execute()
        self.assertEqual(self.log, [("apply", [], []), ("stop_if_unused",)])


def test_our_service_switched_off_in_windows_is_switched_on_again(monkeypatch):
    """Отчёты 22.0.1.110–.144: StartService 1058 при каждом запуске — службу выключил «оптимизатор» Windows."""
    from dns import local_proxy_windows as windows

    calls, answers = [], {"start": [(1058, "1058"), (0, "")]}

    def sc(*args, **_kwargs):
        calls.append(args)
        return answers["start"].pop(0) if args[0] == "start" else (0, "")

    monkeypatch.setattr(windows, "_sc", sc)
    assert windows.start_service("ZapretDnsCrypt") == (True, "")
    assert calls == [("start", "ZapretDnsCrypt"), ("config", "ZapretDnsCrypt", "start=", "auto"), ("start", "ZapretDnsCrypt")]


if __name__ == "__main__":
    unittest.main()
