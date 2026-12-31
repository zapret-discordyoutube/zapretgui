"""Проверки отдельных разделов BlockCheck.

Каждая функция отвечает за один раздел отчёта: собирает факты через
``diagnostics.net_access``, отдаёт их чистому судье своего модуля
(``ipv6_check.judge``, ``system_state.judge``, ``speed_check.summarize_speed``…)
и возвращает готовый итог. Порядок разделов и общий отчёт — дело движка
(``diagnostics.engine``); здесь нет ничего про сайты и сервисы.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace

from diagnostics import (
    block_cause,
    block_kind,
    cut_window,
    filter_habits,
    filter_place,
    ipv6_check,
    my_network,
    name_speed,
    net_access,
    outside_check,
    quic_probe,
    registry,
    report_text,
    selectivity,
    self_check,
    service_view,
    speed_check,
    subnet_whitelist,
    system_state,
    tcp_stats,
    udp_burst,
    upload_probe,
)
from diagnostics import problems as problem_rules
from diagnostics.privacy import mask_ip, mask_prefix, mask_public_ip
from diagnostics.limits import FILTER_MAX_TTL, FREEZE_READ_TIMEOUT, OUTSIDE_NEEDS_S, QUIC_RECHECK_NEEDS_S, RECHECK_SITES
from diagnostics.run_context import Probe, Run, Stopped
from diagnostics.services import Service
from diagnostics.tls_probe import KIND_RESET, ProbeResult
from diagnostics.verdict import Level, ReachState
from utils.dns_wire import TYPE_AAAA
from utils.ip_owner import lookup_ip_owner
from utils.socket_cancel import SocketCancel
from utils.hidden_errors import hidden_error

Emit = Callable[[str], None]


def start_registry() -> Callable[[float, SocketCancel], registry.Index]:
    """Запускает обновление списка реестра РКН и возвращает «ждалку» его итога.

    Список качается своим потоком, а не потоком прогона: если сеть медленная,
    проверка его не ждёт и берёт тот, что уже лежит на диске, а скачивание
    доходит до конца само — следующей проверке достанется свежий.
    """
    folder = registry.default_folder()
    done = threading.Event()
    result: list[registry.Index] = []

    def _fetch(url: str, etag: str) -> registry.Fetched | None:
        got = net_access.download_file(url, etag)
        if got is None:
            return None
        body, new_etag = got
        return registry.Fetched(body=body, etag=new_etag, unchanged=body is None)

    def _work() -> None:
        try:
            result.append(registry.refresh(folder, _fetch))
        except Exception:
            hidden_error()
        finally:
            done.set()

    threading.Thread(target=_work, name="blockcheck-registry", daemon=True).start()

    def wait(seconds: float, cancel: SocketCancel) -> registry.Index:
        # «Стоп» снимает ожидание сразу; само скачивание идёт дальше.
        deadline = time.monotonic() + max(0.0, seconds)
        while not done.wait(min(0.1, max(0.0, deadline - time.monotonic()))):
            if cancel.cancelled or time.monotonic() >= deadline:
                break
        return result[0] if result else registry.load(folder)

    return wait


def _dns_provider(ip: str) -> tuple[str, str, str]:
    """(название сервера из списка программы, его раздел, пометка состояния) или пустые строки."""
    try:
        from dns.dns_providers import OUTDATED_DNS_ADDRESS_REPLACEMENTS, find_provider_by_address
    except Exception:
        hidden_error()
        return "", "", ""
    if ip in ("127.0.0.1", "::1"):
        # Адрес этого компьютера: отвечает встроенный шифрованный DNS, если он запущен.
        try:
            from dns.local_proxy import active_mode, active_server

            mode, server = active_mode(), active_server()
        except Exception:
            hidden_error()
            mode, server = "", ""
        if server:
            # Обычная плитка, поставленная через встроенный шифрованный DNS (Windows сама шифровать не умеет).
            return f"шифрованный DNS программы, сервер {server} по DoH", "", ""
        return (f"шифрованный DNS программы, режим {mode}" if mode else "локальный DNS на этом компьютере"), "", ""
    found = find_provider_by_address(ip)
    if found is None:
        # Прежний адрес мог остаться в роутере: программа меняет его только в адаптерах Windows.
        successor = find_provider_by_address(OUTDATED_DNS_ADDRESS_REPLACEMENTS.get(ip, ""))
        return (f"{successor[1]}, прежний адрес, больше не отвечает" if successor else ""), "", ""
    category, name, info = found
    return str(name), str(category), str(info.get("status", ""))


def environment_lines() -> list[str]:
    lines: list[str] = []
    if sys.platform == "win32":
        version = sys.getwindowsversion()
        edition = "Windows 11" if version.build >= 22000 else f"Windows {version.major}"
        lines.append(f"🖥️ {edition} (сборка {version.build})")

    servers = net_access.system_servers()
    if servers:
        described: list[str] = []
        unblock_names: list[str] = []
        blocked_names: list[str] = []
        for ip in servers:
            name, category, status = _dns_provider(ip)
            described.append(f"{ip} ({name})" if name else ip)
            if category == "Для ИИ" and name not in unblock_names:
                unblock_names.append(name)
            if status == "blocked" and name not in blocked_names:
                blocked_names.append(name)
        lines.append(f"🌐 DNS-серверы системы: {', '.join(described)}")
        for name in unblock_names:
            lines.append(
                f"ℹ️ {name} сам меняет адреса части сайтов, чтобы обходить блокировки. "
                "Такие адреса проверяются по сертификату и подменой не считаются."
            )
        for name in blocked_names:
            lines.append(
                f"⚠️ {name} в России блокируется: обычные запросы к нему могут не доходить "
                "или подменяться по дороге. Что отвечает на вашей линии, покажет вкладка «DNS-серверы»."
            )
    return lines


def zapret_status() -> tuple[bool | None, str]:
    try:
        from settings.mode import ALL_WINWS_EXE_NAME_SET, WINWS_EXE_FAMILY_LABEL
        from platforms import current as current_platform

        running = [
            f"{name} (PID {pid})"
            for pid, name in current_platform().processes.list_processes()
            if str(name or "").lower() in ALL_WINWS_EXE_NAME_SET
        ]
        # Where the engine is not a program of the process list by that name (Linux: nfqws2 behind the root helper)
        # the engine interface knows it; Windows answers an empty list.
        running += [f"nfqws2 (PID {pid})" for pid in current_platform().engine.running_pids()]
    except Exception as exc:
        return None, f"⚠️ Zapret: не удалось проверить процессы ({exc})"
    if running:
        return True, f"✅ Zapret запущен: {', '.join(running)}"
    return False, f"❌ Zapret не запущен ({WINWS_EXE_FAMILY_LABEL} нет среди процессов)"


def routed_adapters() -> tuple[str, ...] | None:
    """VPN-адаптеры, через которые сейчас идёт интернет. Пусто — напрямую; None — узнать не удалось."""
    try:
        return tuple(system_state._read_tunnels_routed())
    except Exception:
        hidden_error()
        return None


def tools_line(other_tools, in_path) -> str:
    """Строка отчёта о запущенных VPN, прокси и программах обхода. Пусто — их нет."""
    from utils.bypass_tools import tool_kind

    if not other_tools and not in_path:
        return ""
    parts = []
    if in_path:
        parts.append(
            f"На дороге проверки стоит: {', '.join(in_path)} — результат показывает сеть вместе с этим, "
            "а не «чистую» сеть провайдера."
        )
    idle = [name for name in other_tools if name not in in_path]
    proxies = [name for name in idle if tool_kind(name) == "proxy"]
    vpns = [name for name in idle if tool_kind(name) == "vpn"]
    if vpns and not any(name.startswith("VPN-подключение") for name in in_path):
        parts.append(f"VPN запущен, но не подключён: {', '.join(vpns)} — интернет идёт мимо него.")
    if proxies:
        parts.append(
            f"Работает прокси: {', '.join(proxies)}. Проверка ходит в сеть напрямую, мимо прокси; браузер "
            "и приложения, которым он назначен, могут открывать то, что здесь закрыто."
        )
    return "ℹ️ " + " ".join(parts) if parts else ""


def download(run: Run, host: str, path: str) -> ProbeResult | None:
    """Загрузка файла для проверки обрыва."""
    ip = net_access.known_address(run, host)
    if not ip:
        return None
    from diagnostics.freeze_check import READ_LIMIT

    return net_access.fetch(run, host, ip, path, read_limit=READ_LIMIT, read_timeout=FREEZE_READ_TIMEOUT)


def upload(run: Run, host: str, path: str) -> upload_probe.UploadVerdict | None:
    """Проверка отправки данных на тот же сервер. None — адреса нет или проверку сняли."""
    ip = net_access.known_address(run, host)
    if not ip or run.dns_cancelled():
        return None
    facts = upload_probe.collect(host, ip, path, submit=run.submit, cancel=run.probe_cancel)
    return upload_probe.judge(facts)


def _system_has_ipv6_route() -> bool | None:
    """Считает ли Windows, что по IPv6 есть дорога в интернет. None — не Windows или ошибка."""
    if sys.platform != "win32":
        return None
    from dns.system_dns import internet_route

    return bool(internet_route().has_ipv6)


def check_ipv6(run: Run) -> ipv6_check.Ipv6Verdict:
    facts = ipv6_check.collect(
        has_route=_system_has_ipv6_route,
        lookup=lambda host: net_access.doh_lookup(run, host, TYPE_AAAA)[1],
        get=lambda host, ip: net_access.get(run, host, ip, "/"),
        submit=run.submit,
    )
    return ipv6_check.judge(facts)




_CLOCK_HOST = "www.google.com"


def clock_skew(run: Run) -> float | None:
    """На сколько секунд часы компьютера впереди времени сервера. None — узнать не удалось."""
    from email.utils import parsedate_to_datetime

    addresses = net_access.doh_lookup(run, _CLOCK_HOST)[1]
    if not addresses:
        return None
    result = net_access.get(run, _CLOCK_HOST, addresses[0], "/generate_204", read_limit=1)
    local = time.time()
    # Время сервера — в заголовке Date, а не в теле ответа (у /generate_204 тела нет).
    if not result.server_date:
        return None
    try:
        return local - parsedate_to_datetime(result.server_date).timestamp()
    except (TypeError, ValueError):
        return None


def check_system(
    run: Run, services: dict[str, Service], zapret_running: bool | None = None, *, intercept: bool = True
) -> tuple[system_state.SystemItem, ...]:
    """Состояние компьютера. ``intercept`` — ещё и самопроверка перехвата: соединение с
    адресом-пустышкой 192.0.2.1 браузер не открывает, поэтому она — только в глубокой диагностике."""
    hosts = tuple(dict.fromkeys(target.host for service in services.values() for target in service.targets))
    # Самопроверка идёт рядом с чтением системы: перехват соединений на компьютере — тоже «Компьютер».
    pending = run.submit(self_check.collect, cancel=run.probe_cancel) if intercept else None
    facts = system_state.collect_facts(check_hosts=hosts, clock_skew=lambda: clock_skew(run))
    items = system_state.judge(facts, zapret_running=zapret_running)
    extra = self_check.judge(pending.result()) if pending is not None else None
    return (*items, extra) if extra is not None else items




DNS_FINDING_LEVEL = {"fail": Level.FAIL, "warn": Level.WARN}


def dns_finding_parts(finding: dict) -> dict:
    """Готовые части находки про DNS: заголовок, все серверы парами «сервис, адрес» и пояснение.

    Пусто, если проверка их не дала: тогда экран делит фразу сам.
    """
    title = str(finding.get("title") or "")
    if not title:
        return {}
    servers = [[str(pair[0]), str(pair[1])] for pair in finding.get("servers") or () if len(pair) == 2]
    return {"title": title, "servers": servers, "note": str(finding.get("note") or "")}


def finish_dns_servers(run: Run, future: Future, emit: Emit) -> dict | None:
    """Итог проверки DNS-серверов для полной проверки: печатает раздел и возвращает словарь."""
    try:
        result = run.wait(future)
    except Stopped:
        raise
    except Exception as exc:
        emit(f"❔ DNS-серверы: проверка не выполнилась ({exc})")
        return None
    if not isinstance(result, dict):
        return None
    findings = [
        {"level": str(item.get("level") or "info"), "text": str(item.get("text") or ""), **dns_finding_parts(item)}
        for item in result.get("findings") or ()
        if item.get("text")
    ]
    text = str(result.get("text") or "")
    return {"level": str(result.get("level") or "unknown"), "findings": findings, "text": text}


def find_filter_place(
    run: Run,
    collected: dict[str, list[Probe]],
    *,
    zapret_running: bool | None = None,
    other_tools=(),
    own_asn: str = "",
) -> dict | None:
    """Где стоит фильтр — по нескольким сайтам, которые режут по имени (см. ``diagnostics.filter_place``)."""
    from diagnostics import block_cause, path_trace

    candidates = filter_place.pick_candidates(
        (
            probe.host,
            probe.reach.ip if probe.reach is not None else "",
            probe.quic is not None and probe.quic.code == quic_probe.QUIC_BLOCKED_BY_NAME,
            # По TCP ищется только фильтр, который рвёт соединение сбросом, и только доказанная блокировка по имени.
            probe.cause is not None and probe.cause.code == block_cause.CAUSE_BY_NAME and tcp_reset_seen(probe),
        )
        for probes in collected.values()
        for probe in probes
    )
    if run.dns_cancelled():
        return None
    # Блокировок по имени нет — дорогу всё равно показываем: по первому открывшемуся сайту.
    plain = next(
        (
            probe
            for probes in collected.values()
            for probe in probes
            if probe.reach is not None and probe.reach.ok and probe.reach.ip and ":" not in probe.reach.ip
        ),
        None,
    )
    pairs = {filter_place.METHOD_QUIC: path_trace.send_pair, filter_place.METHOD_TCP: path_trace.tcp_pair}

    distances: dict[str, int | None] = {}

    def _distance(ip: str, traced, cancel) -> int | None:
        # Расстояние у сайта одно на оба способа: второй раз не меряем.
        if ip not in distances:
            around = len(traced.hops) if traced is not None and traced.supported and traced.reached else 0
            distances[ip] = path_trace.tcp_distance(ip, cancel=cancel, around=around)
        return distances[ip]

    def _locate(method: str, host: str, ip: str, traced) -> path_trace.FilterFacts:
        return path_trace.locate_filter(
            ip,
            host,
            max_ttl=FILTER_MAX_TTL,
            cancel=run.probe_cancel,
            pair=pairs[method],
            distance_of=lambda address, cancel: _distance(address, traced, cancel),
        )

    def _trace(ip: str) -> path_trace.RouteTrace:
        return path_trace.trace_route(ip, should_stop=run.dns_cancelled)

    facts = filter_place.collect(candidates, locate=_locate, trace=_trace, submit=run.submit)
    if run.dns_cancelled():
        return None
    judged = [(item, filter_place.judge_site(item)) for item in facts]
    verdicts = [verdict for _item, verdict in judged if verdict is not None]
    # Узлы показываем по сайту, где место найдено; если нигде — по первому.
    shown_facts, shown = next(
        ((item, verdict) for item, verdict in judged if verdict is not None and verdict.hop),
        next(((item, verdict) for item, verdict in judged if verdict is not None), (None, None)),
    )

    def _owner(ip: str) -> tuple[str, str] | None:
        owner = lookup_ip_owner(ip, lambda name, rtype: net_access.doh_ask(run, name, rtype))
        return (owner.asn, owner.owner) if owner is not None and (owner.asn or owner.owner) else None

    route = shown_facts.trace if shown_facts else None
    if route is None and not candidates and plain is not None:
        route = _trace(plain.reach.ip)
    hops = filter_place.describe_hops(route, own_asn=own_asn, owner_of=_owner)
    placement = filter_place.aggregate(verdicts, hops, zapret_running=zapret_running, other_tools=other_tools)
    place = filter_place.report(placement, verdicts, hops, shown)
    place.update(filter_place.mechanisms(verdicts, _dns_place(run, _trace)))
    if shown is None and plain is not None and hops:
        place["host"], place["address"] = plain.host, plain.reach.ip
    return place


def live_services(services: dict, verdict_of: Callable, publish: Callable[[list], None]) -> Callable:
    """Возвращает приёмник «сайт проверен»: сервис уходит на экран, как только готовы все его адреса.

    ``verdict_of(сервис, пробы)`` даёт итог сервиса, ``publish(список)`` получает
    готовые сервисы в том же виде, что и в итоговом отчёте. После перепроверки
    движок кладёт окончательный список — он заменяет этот предварительный.
    """
    lock = threading.Lock()
    done: dict[str, list[Probe]] = {}
    # Готовые записи сервисов: пересчитывается только тот, что сейчас завершился,
    # а не все готовые на каждом сайте (было O(N²) сборок за прогон).
    entries: dict[str, dict] = {}

    def on_probe(key: str, probe: Probe) -> None:
        with lock:
            probes = done.setdefault(key, [])
            probes.append(probe)
            if len(probes) < len(services[key].targets):
                return
            probes = list(probes)
        service = {key: services[key]}
        entry = report_text.services_report(service, {key: verdict_of(services[key], probes)}, {key: probes})[0]
        with lock:
            entries[key] = entry
            # Под замком: снимок, собранный раньше, не перебьёт более полный.
            publish([entries[name] for name in services if name in entries])

    return on_probe


def dns_problems(dns_servers: dict | None) -> list[dict]:
    """Находки проверки DNS-серверов строками итога."""
    found: list[dict] = []
    for finding in (dns_servers or {}).get("findings") or ():
        level = DNS_FINDING_LEVEL.get(finding["level"])
        if level is not None:
            found.append(
                problem_rules.problem(
                    level,
                    finding["text"],
                    action="dns",
                    kind=block_kind.KIND_DNS,
                    parts=dns_finding_parts(finding),
                    section=problem_rules.SECTION_DNS_SERVERS,
                )
            )
    return found


def check_subnets(run: Run, emit: Emit) -> subnet_whitelist.SubnetVerdict | None:
    """Подтверждение «белых списков» по десяткам сетей; строка в текстовый отчёт."""
    facts = subnet_whitelist.collect(submit=run.net_lane.submit, cancel=run.probe_cancel)
    verdict = subnet_whitelist.judge(facts)
    if verdict is not None:
        meaning = {
            subnet_whitelist.CODE_CONFIRMED: "похоже на белый список",
            subnet_whitelist.CODE_REFUTED: "зарубежные сети открыты — это не белый список",
            subnet_whitelist.CODE_UNCLEAR: "картина неясная",
        }[verdict.code]
        emit(f"ℹ️ Подсети: {verdict.text} — {meaning}")
    return verdict


def _dns_place(run: Run, trace: Callable):
    """Где перехватывают обычные DNS-запросы (см. ``diagnostics.dns_place``). None — проверку сняли."""
    from diagnostics import dns_place

    route = run.submit(trace, dns_place.DNS_SERVER)
    facts = dns_place.collect(
        lambda ttl: dns_place.ask_with_ttl(dns_place.DNS_SERVER, ttl, cancel=run.probe_cancel), submit=run.submit
    )
    try:
        traced = route.result()
    except Exception:
        hidden_error()
        traced = None
    reached = traced is not None and traced.supported and traced.reached
    return dns_place.judge(replace(facts, distance=len(traced.hops) if reached else 0))


def check_udp_burst(run: Run) -> udp_burst.BurstVerdict | None:
    """Серии UDP-пакетов: не замирает ли поток после первых двух десятков (см. ``diagnostics.udp_burst``)."""
    facts = udp_burst.check_bursts(
        lambda host, port: udp_burst.send_burst(host, port, cancel=run.probe_cancel), submit=run.submit
    )
    return None if run.dns_cancelled() else udp_burst.judge(facts)


HABIT_SITES = 3
# Срок одной пробы дробления: их десятки подряд к одному адресу. Сервер отвечает на приветствие за доли
# секунды; на линии, где фильтр молча глотает пакеты, три секунды на пробу давали полторы минуты на шаг.
HABIT_TIMEOUT_S = 2.0
ECH_HOST = "www.cloudflare.com"


def check_filter_habits(run: Run, collected: dict[str, list[Probe]], *, tools=()) -> dict | None:
    """Как работает фильтр: какое дробление приветствия проходит и режется ли ECH.

    ``tools`` — запущенные Zapret, VPN и другие программы обхода: пробы идут через
    них, поэтому вывод помечается как «сеть вместе с обходом».
    """
    from diagnostics import block_cause, browser_hello

    def _send(ip: str, parts: tuple[bytes, ...], pause: float, *, flight: bool = False) -> str:
        return browser_hello.send_parts(
            ip, parts, pause=pause, timeout=HABIT_TIMEOUT_S, cancel=run.probe_cancel, flight=flight
        ).kind

    def _rest(seconds: float) -> None:
        # Передышка между соединениями к одному адресу; «Стоп» её не ждёт.
        run.pause(seconds)

    probes = [probe for items in collected.values() for probe in items]
    # Дробление сравнивается только там, где блокировка по имени уже доказана. С каждого сервиса —
    # один адрес, и сначала из разных сетей: три адреса одного Discord показали бы одно и то же трижды.
    blocked: dict[str, Probe] = {}
    spare: dict[str, Probe] = {}
    networks: set[str] = set()
    for items in collected.values():
        for probe in items:
            ip = probe.reach.ip if probe.reach is not None else ""
            if not ip or ":" in ip or probe.cause is None or probe.cause.code != block_cause.CAUSE_BY_NAME:
                continue
            network = ".".join(ip.split(".")[:2])
            if network in networks:
                spare.setdefault(ip, probe)
            else:
                blocked[ip] = probe
                networks.add(network)
            break
    blocked.update({ip: probe for ip, probe in spare.items() if ip not in blocked})
    cloudflare = next(
        (probe for probe in probes if probe.host == ECH_HOST and probe.reach is not None and probe.reach.ok and ":" not in probe.reach.ip),
        None,
    )
    if run.dns_cancelled() or (not blocked and cloudflare is None):
        return None
    ech_future = run.submit(filter_habits.check_ech, cloudflare.reach.ip, send=_send) if cloudflare is not None else None
    split_futures = [
        run.submit(filter_habits.check_split, probe.host, ip, send=_send, pause=_rest)
        for ip, probe in list(blocked.items())[:HABIT_SITES]
    ]
    splits = [verdict for verdict in (filter_habits.judge_split(run.wait(future)) for future in split_futures) if verdict is not None]
    ech = filter_habits.judge_ech(run.wait(ech_future) if ech_future is not None else None)
    report = filter_habits.summarize(splits, ech, tools=tools)
    if report is None:
        return None
    return report


def tcp_reset_seen(probe: Probe) -> bool:
    """Основное соединение с сайтом оборвалось сбросом (а не тишиной)."""
    return probe.reach is not None and probe.reach.kind == KIND_RESET


def _name_speed(run: Run, collected: dict[str, list[Probe]], services) -> dict | None:
    """Замедление по имени сайта — у сайтов, которые открылись. None — проверять нечего или контроль не вышел."""
    labels: dict[str, str] = {}
    # Имён проверяется немного: сначала главный адрес каждого сервиса, затем вторые адреса
    # (у YouTube это видеосервер — замедляли именно его).
    for place in (0, 1):
        for key, probes in collected.items():
            opened = [probe for probe in probes if probe.reach_state == ReachState.OK and not services[key].control]
            # Вторым идёт именно видеосервер, а не просто следующий по списку адрес (у YouTube это превью).
            order = sorted(opened, key=lambda item: (not item.target.main, not item.target.discover_googlevideo))
            for probe in order[place : place + 1]:
                labels.setdefault(probe.host, services[key].label)
    ip = net_access.known_address(run, name_speed.SERVER_HOST) if labels else ""
    if not ip or run.dns_cancelled():
        return None
    facts = name_speed.collect(
        list(labels), lambda name: name_speed.download(ip, name, cancel=run.probe_cancel), should_stop=run.dns_cancelled
    )
    control, verdicts = name_speed.judge(facts)
    if control is None or not verdicts:
        return None
    slow = [labels[item.name] for item in verdicts if item.code == name_speed.SLOW]
    cut = [labels[item.name] for item in verdicts if item.code == name_speed.CUT]
    if cut:
        headline = f"Обрывают поток по имени сайта: {', '.join(dict.fromkeys(cut))}"
        if slow:
            headline += f"; замедляют: {', '.join(dict.fromkeys(slow))}"
    elif slow:
        headline = f"Замедляют по имени сайта: {', '.join(slow)}"
    else:
        headline = "Замедления по имени сайта не видно: с именами сайтов скорость та же, что с обычным"
    slow = slow + cut
    states = {name_speed.SLOW: "warn", name_speed.CUT: "warn", name_speed.FINE: "ok"}
    return {
        "level": "warn" if slow else "ok",
        "headline": headline,
        "server": name_speed.SERVER_HOST,
        "control": name_speed.speed_text(control),
        "items": [
            {
                "name": labels[item.name],
                "host": item.name,
                "kbps": None if item.kbps is None else round(item.kbps, 1),
                "state": states.get(item.code, "unknown"),
                "text": item.text,
            }
            for item in verdicts
        ],
    }


def _matrix_cell(run: Run) -> Callable[[str, str], selectivity.Cell]:
    """Одна ячейка таблицы: приветствие TLS 1.3 и первый пакет QUIC с этим именем на этом адресе."""

    def cell(name: str, ip: str) -> selectivity.Cell:
        # TLS и QUIC идут одновременно, и сроки короче обычных: таблица сравнивает десятки сочетаний, и при
        # блокировке каждое молчание стоит целого срока. Два пакета QUIC оставлены: одно молчание UDP ничего не доказывает.
        quic_future = run.submit(
            quic_probe.quic_hello,
            ip,
            name or None,
            attempts=2,
            timeout=selectivity.QUIC_TIMEOUT_S,
            cancel=run.probe_cancel,
        )
        hello = block_cause.tls_hello(
            ip, name or None, cancel=run.probe_cancel, version=block_cause.TLS_1_3, timeout=selectivity.TLS_TIMEOUT_S
        )
        quic_ms = quic_future.result()
        if hello.answered:
            tls = selectivity.ANSWERED
        elif hello.kind in (block_cause.HELLO_RESET, block_cause.HELLO_TIMEOUT):
            tls = selectivity.CUT
        elif hello.kind == block_cause.HELLO_CONNECT:
            tls = selectivity.NO_CONNECT
        else:
            tls = selectivity.UNKNOWN
        if quic_ms is not None:
            quic = selectivity.ANSWERED
        else:
            # Снятая «Стопом» или сроком проба ничего не говорит об адресе: это не обрыв.
            quic = selectivity.UNKNOWN if run.probe_cancel.cancelled else selectivity.CUT
        return selectivity.Cell(tls, quic, hello.ms, quic_ms)

    return cell


def recheck_quic(run: Run, probes: list[Probe]) -> None:
    """QUIC «по имени» спрашивается ещё раз — когда остальные проверки закончились, до выводов.

    В залпе пакет с именем сайта мог пропасть и на повторе, а позже пройти: так было в отчёте с МТС
    (15.11.2026), где строка сайта говорила «блокируется по имени», а таблица имён и адресов на том же
    адресе получила ответ. Ответил сейчас — пакет теряется через раз (``QUIC_FLAKY``), и это видят все
    выводы сразу: проблемы, путь запроса, строки карточки.
    """
    picked = [
        probe
        for probe in probes
        if probe.quic is not None
        and probe.quic.code == quic_probe.QUIC_BLOCKED_BY_NAME
        and probe.reach is not None
        and probe.reach.ip
    ][:RECHECK_SITES]
    if not picked or run.dns_cancelled() or run.deadline - time.monotonic() < QUIC_RECHECK_NEEDS_S:
        return
    futures = [(probe, run.submit(quic_probe.quic_hello, probe.reach.ip, probe.host, cancel=run.probe_cancel)) for probe in picked]
    for probe, future in futures:
        try:
            again_ms = run.wait(future)
        except Stopped:
            raise
        except Exception:
            hidden_error()
            continue
        if run.probe_cancel.cancelled:
            # Снятый пакет ничего не говорит: остаётся первый вывод.
            return
        probe.quic = quic_probe.judge_again(probe.quic, probe.host, again_ms)


def annotate_selectivity(run: Run, report: list[dict], collected: dict[str, list[Probe]], services) -> None:
    """Таблица «имя × адрес × протокол» у сервисов с сигналом беды: блокировка избирательна, судить по одному адресу нельзя."""
    for item in report:
        key = str(item.get("key") or "")
        probes = collected.get(key) or []
        if not probes or services[key].control or run.dns_cancelled():
            continue
        quic_codes = [probe.quic.code if probe.quic else "" for probe in probes]
        causes = [probe.cause.code if probe.cause else "" for probe in probes]
        # Адреса сайта разошлись: на одних соединение открылось, на других сброшено — это тоже сигнал.
        mixed = [
            "адреса дают разный исход"
            for probe in probes
            if {kind == "ok" for _ip, kind in getattr(probe, "tried", ())} == {True, False}
        ]
        if not selectivity.needs_matrix(quic_codes, causes, [probe.unstable for probe in probes] + mixed):
            continue
        ordered = sorted(probes, key=lambda probe: not probe.target.main)
        addresses = [(probe.host, probe.reach.ip) for probe in ordered if probe.reach is not None and probe.reach.ip]
        # Адреса, которые перебирал сам сайт: одно имя на каждом из них, чтобы видеть, какой пускает, а какой нет.
        for probe in ordered:
            addresses.extend((probe.host, ip) for ip, _kind in getattr(probe, "tried", ()) if ip and ":" not in ip)
        facts = selectivity.collect(
            [probe.host for probe in ordered], addresses, _matrix_cell(run), submit=run.submit, should_stop=run.dns_cancelled
        )
        verdict = selectivity.judge(facts)
        if verdict is not None:
            item["selectivity"] = verdict.as_dict()


def check_name_speed(run: Run, collected: dict[str, list[Probe]], services) -> dict | None:
    """Замер потока по имени для проверки одного сайта («Проверка домена»): сам сайт и его видеосервер."""
    return _name_speed(run, collected, services)


def speed_problems(speed: dict | None, *, zapret_running: bool | None) -> list[dict]:
    """Проблемы «сайт открывается, но его замедляют по имени». Пусто — замедления нет."""
    found = []
    for item in ((speed or {}).get("names") or {}).get("items") or ():
        if item.get("state") != "warn":
            continue
        advice = (
            "Замедление по имени обходится так же, как блокировка по имени: фильтр не должен увидеть имя сайта. "
            + (
                "Сейчас Zapret запущен, но для этого сайта выбранный пресет замедление не снимает — "
                "попробуйте другой пресет или «Подбор стратегии»."
                if zapret_running
                else "Запустите Zapret; если не поможет — подберите стратегию для этого сайта."
            )
        )
        found.append(
            problem_rules.problem(
                Level.WARN,
                f"{item.get('name')} открывается, но медленно: {item.get('text')}",
                (advice,),
                action="start_zapret" if zapret_running is False else "strategy",
                target=str(item.get("host") or ""),
                kind=block_kind.KIND_SNI,
                title=str(item.get("name") or ""),
                section=problem_rules.SECTION_SPEED,
            )
        )
    return found


# Сколько секунд общего срока проверки оставить после ожидания замороженного сайта — на итог и запись отчёта.
CROWD_RESERVE_S = 10.0


def check_crowd(run: Run, collected: dict[str, list[Probe]], services, *, tools=()) -> dict | None:
    """Замирает ли сайт от нескольких соединений сразу (см. ``diagnostics.crowd_probe``).

    Идёт самой последней: проба сама может остановить сайт на пару минут. При
    работающем обходе (``tools``) не делается — мерили бы обход, а не линию.
    """
    from diagnostics import browser_hello, crowd_probe

    if tools:
        return None
    # Сайт, который открылся: основная проверка открывает его как Chrome, иначе сравнивать не с чем.
    site = next(
        (
            probe
            for key, probes in collected.items()
            if not services[key].control
            for probe in probes
            if probe.target.main
            and probe.reach_state == ReachState.OK
            and probe.reach is not None
            and ":" not in probe.reach.ip
            and not probe.unstable
        ),
        None,
    )
    control = next(
        (
            probe
            for key, probes in collected.items()
            if services[key].control
            for probe in probes
            if probe.reach_state == ReachState.OK and probe.reach is not None and ":" not in probe.reach.ip
        ),
        None,
    )
    if site is None or control is None or run.dns_cancelled():
        return None

    def _hello(ip: str, host: str) -> str:
        return browser_hello.send_hello(ip, host, cancel=run.probe_cancel).kind

    def _together(calls) -> list[str]:
        return [future.result() for future in [run.submit(call) for call in calls]]

    facts = crowd_probe.collect(
        site.host,
        site.reach.ip,
        hello=_hello,
        together=_together,
        control=lambda: _hello(control.reach.ip, control.host),
        wait=run.pause,
        clock=time.monotonic,
        max_wait=max(0.0, run.deadline - time.monotonic() - CROWD_RESERVE_S),
    )
    verdict = crowd_probe.judge(facts)
    if verdict is None:
        return None
    levels = {crowd_probe.CROWD_NONE: "ok", crowd_probe.CROWD_FREEZE: "warn", crowd_probe.CROWD_STUCK: "warn"}
    return {
        "state": verdict.code,
        "level": levels.get(verdict.code, "unknown"),
        "host": facts.host,
        "address": facts.ip,
        "label": next(services[key].label for key, probes in collected.items() if site in probes),
        # Слово итога и исходы по строкам — готовыми словами: экран их только показывает.
        "status": crowd_probe.STATUS[verdict.code],
        "rows": crowd_probe.rows(facts),
        "text": service_view.sentence(verdict.text),
        "advice": verdict.advice,
        # Факты как есть: исход одиночного соединения до пачки, каждого из пачки и одиночного после.
        "before": facts.before,
        "crowd": list(facts.crowd),
        "after": facts.after,
        "control": facts.control,
        "recovered_s": None if facts.recovered_s is None else round(facts.recovered_s, 1),
        "waited_s": round(facts.waited_s, 1),
    }


def check_quic_fallback(run: Run, collected: dict[str, list[Probe]], services, *, visit=None) -> dict | None:
    """Цена отката с QUIC на TCP у сайта, который открывается по TCP, а QUIC режут (см. ``diagnostics.quic_fallback``).

    Только когда на компьютере есть Edge или Chrome и хотя бы у одного сайта QUIC закрыт или молчит; браузер
    открывает один такой сайт по два раза с QUIC и без него.
    """
    from blockcheck import browser_check
    from diagnostics import quic_fallback

    visit = visit or browser_check.open_in_browser
    if visit is browser_check.open_in_browser and not browser_check.find_browser():
        return None
    site = next(
        (
            probe
            for key, probes in collected.items()
            if not services[key].control
            for probe in probes
            if probe.target.main
            and probe.reach_state == ReachState.OK
            and probe.quic is not None
            and probe.quic.code in (quic_probe.QUIC_BLOCKED_BY_NAME, quic_probe.QUIC_SILENT)
        ),
        None,
    )
    if site is None or run.dns_cancelled():
        return None
    facts = quic_fallback.collect(site.host, visit=visit, cancelled=run.dns_cancelled)
    if run.dns_cancelled():
        return None
    verdict = quic_fallback.judge(facts)
    return {**verdict.as_dict(), "label": next(services[key].label for key, probes in collected.items() if site in probes)}


def crowd_problems(crowd: dict | None, *, zapret_running: bool | None) -> list[dict]:
    """Проблема «сайт замирает от нескольких соединений сразу». Пусто — такого нет."""
    if not crowd or crowd.get("level") != "warn":
        return []
    return [
        problem_rules.problem(
            Level.WARN,
            str(crowd.get("text") or ""),
            (str(crowd.get("advice") or ""),),
            action="start_zapret" if zapret_running is False else "strategy",
            target=str(crowd.get("host") or ""),
            kind=block_kind.KIND_SNI,
            title=str(crowd.get("label") or ""),
            section=problem_rules.SECTION_CROWD,
        )
    ]


def check_speed(run: Run, collected=None, services=None) -> dict | None:
    """Скорость зарубежных серверов против российских и замедление по имени сайта.

    Идёт последней, когда остальная нагрузка спала. ``collected`` и ``services`` —
    проверенные сайты: у открывшихся ищется замедление по имени.
    """

    # Доля повторных передач за загрузку с каждого сервера: серверы качаются по очереди, счётчики системы
    # за это время — по одной загрузке (см. ``diagnostics.tcp_stats``).
    losses: dict[str, tcp_stats.LossVerdict] = {}

    def download(server: speed_check.SpeedServer) -> tuple[int, float] | None:
        ip = net_access.known_address(run, server.host)
        if not ip:
            return None
        started = time.monotonic()
        stop_at = started + speed_check.SAMPLE_SECONDS
        with tcp_stats.measure() as window:
            result = net_access.fetch(
                run,
                server.host,
                ip,
                server.path,
                read_limit=speed_check.SAMPLE_BYTES,
                # Качаем не дольше отведённого: на медленной линии три мегабайта шли бы минуту.
                body_done=lambda _body: time.monotonic() >= stop_at,
            )
        losses[server.host] = window.verdict()
        if not result.ok:
            return None
        return int(result.body_size), time.monotonic() - started

    samples = speed_check.check_speed(download, should_stop=run.dns_cancelled)
    if not samples:
        return None
    report = speed_check.summarize_speed(samples)
    slow = report.level == Level.WARN
    names = _name_speed(run, collected, services) if collected and services else None
    return {
        "level": report.level.value,
        "headline": report.headline,
        "names": names,
        "items": [
            {
                "name": item.server.name,
                "host": item.server.host,
                "domestic": item.server.domestic,
                "kbps": None if item.kbps is None else round(item.kbps, 1),
                "state": "unknown" if item.kbps is None else ("warn" if slow and not item.server.domestic else "ok"),
                "text": speed_check.speed_text(item.kbps),
                # Потери на линии за эту загрузку; нет — счётчики системы прочитать не удалось.
                "retransmits": losses[item.server.host].as_dict() if item.server.host in losses else None,
            }
            for item in samples
        ],
    }


def check_network(run: Run, other_tools) -> dict:
    """«Ваша сеть»: внешний адрес, провайдер и адрес компьютера — готовым словарём для отчёта."""

    def _fetch(server: str) -> bytes | None:
        result = net_access.fetch(run, my_network.TRACE_HOST, server, my_network.TRACE_PATH, read_limit=2048)
        return bytes(result.body) if result.ok and result.body else None

    def _probe(ttl: int) -> tuple[str, float | None] | None:
        if run.dns_cancelled():
            return None
        return net_access.ping_hop(my_network.TRACE_SERVERS[0], ttl, timeout_ms=my_network.PING_TIMEOUT_MS)

    facts = my_network.collect(
        probe=_probe,fetch=_fetch, # Владельца сети спрашиваем шифрованным путём: иначе за него ответил бы перехватчик DNS.
        owner_of=lambda ip: lookup_ip_owner(ip, lambda name, rtype: net_access.doh_ask(run, name, rtype)),)
    lines = my_network.judge(facts, bypass_tools=other_tools)
    owner = facts.owner
    provider = " · ".join(part for part in ((owner.owner if owner else ""), (f"AS{owner.asn}" if owner and owner.asn else "")) if part)
    return {
        # В отчёт идёт скрытый адрес: им делятся; провайдер, сеть и страна остаются.
        "external_ip": mask_ip(facts.external_ip),
        "country": facts.country,
        "provider": provider,
        "asn": owner.asn if owner else "",
        "prefix": mask_prefix(owner.prefix) if owner else "",
        "local_ip": mask_public_ip(facts.local_ip),
        "ip_masked": bool(facts.external_ip),
        "lines": [{"state": line.state, "name": line.name, "text": line.text} for line in lines],
    }


def ask_outside(run: Run, services: dict[str, Service], done_probes: list) -> None:
    """Сайты без дороги и после перепроверки: живы ли они снаружи (сервер Zapret DNS).

    Только по галочке: само соединение с сервером проекта выдаёт программу.
    Только встроенные сайты: свои домены пользователя (ключ ``user:``) на сервер
    не уходят. Контрольные не спрашиваются: по ним судят о сети целиком.
    """
    failed = [
        probe
        for key, _target, probe, _error in done_probes
        if probe is not None
        and probe.reach_state in (ReachState.IP_BLOCK, ReachState.DPI)
        and not key.startswith("user:")
        and not services[key].control
    ]
    if not failed or run.dns_cancelled() or run.deadline - time.monotonic() < OUTSIDE_NEEDS_S:
        return
    # Страница оборвалась раньше окна «16 КБ»: сервер грузит её целиком по тому же пути.
    pages = {
        probe.host: probe.target.path or "/"
        for probe in failed
        if cut_window.result_cut(probe.reach) == cut_window.CUT_EARLY
    }
    answers = outside_check.ask(
        [probe.host for probe in failed],
        pages=pages,
        server_ips=lambda: net_access.doh_lookup(run, outside_check.SERVER_HOST)[1],
        cancel=run.probe_cancel,
    )
    for probe in failed:
        probe.outside = answers.get(probe.host, "")
