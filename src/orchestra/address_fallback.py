"""Другой адрес сайта, когда провайдер закрыл его адрес (событие ядра «addr_blocked»).

Оркестратор видит: на одном адресе сайта не помогла ни одна из многих стратегий, запрос уходит и
ответа нет никогда. Так провайдер закрывает адрес, а не имя, и обход тут бессилен (playtester.io на
216.150.1.1 у одного провайдера 2026-12-18: 12 стратегий, все «запрос уходил повторно без ответа»;
другие адреса того же Vercel работали). Тогда программа сама ищет имени другой адрес:

1. спрашивает имя у нескольких эталонных DNS-серверов шифрованным запросом — у CDN ответ зависит от
   сервера и места, и адресов набирается несколько;
2. добавляет соседей известных адресов в той же сети (hosts.address_scan.neighbours);
3. отсеивает, кто принимает соединение (hosts.address_probe.sweep), и настоящей пробой с именем
   сайта (check_address) выбирает первый отвечающий;
4. пишет его в свой блок hosts на сутки (hosts.address_fallback_block) и чистит кэш DNS Windows.

Сеть ходит только по сигналу беды (utils.probe_gate: Why.SIGNAL) — как поиск адресов hosts.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["AddressProbe", "Fallback", "find_alternative", "apply_fallback", "names_on_closed_address", "needless_entries", "probe_address"]

# сколько соседей проверять соединением и сколько лучших проверять настоящей пробой
NEIGHBOURS_LIMIT = 48
PROBE_LIMIT = 6
# ближние номера той же подсети: провайдер часто закрывает один адрес, а сосед того же сайта
# работает (pornhub 2026-12-18: закрыт 66.254.114.41, открыт 66.254.114.40 с *.pornhub.com)
SAME_SUBNET_SPAN = 8


@dataclass(frozen=True, slots=True)
class Fallback:
    host: str
    bad_ip: str
    ip: str = ""
    tried: int = 0
    answers: int = 0  # других адресов дали DNS-серверы
    candidates: int = 0  # всего адресов проверено соединением
    accepted: int = 0  # из них приняли соединение


def _same_subnet(address: str, span: int = SAME_SUBNET_SPAN) -> list[str]:
    """Ближние номера в подсети /24 адреса IPv4, ближние раньше (для IPv6 — пусто)."""
    from ipaddress import IPv4Address, ip_address

    try:
        ip = ip_address(str(address).strip())
    except ValueError:
        return []
    if ip.version != 4:
        return []
    value = int(ip)
    base, number = value & ~0xFF, value & 0xFF
    found = []
    for step in range(1, span + 1):
        for target in (number - step, number + step):
            if 1 <= target <= 254:
                found.append(str(IPv4Address(base | target)))
    return found


def _dns_answers(host: str) -> list[str]:
    from utils.dns_reference import REFERENCE_RESOLVERS
    from utils.dns_wire import TYPE_A, query_doh

    found: list[str] = []
    for resolver in REFERENCE_RESOLVERS:
        try:
            answer = query_doh(resolver.address, host, TYPE_A, timeout_s=3.0)
            values = answer.values(TYPE_A) if answer is not None else []
        except Exception:
            values = []
        for value in values:
            if value not in found:
                found.append(str(value))
    return found


def find_alternative(
    host: str,
    bad_ip: str,
    *,
    resolve: Callable[[str], list[str]] | None = None,
    neighbours: Callable[[list[str]], list[str]] | None = None,
    sweep: Callable[[list[str]], dict[str, float]] | None = None,
    probe: Callable[[str, str], bool] | None = None,
) -> Fallback:
    """Рабочий адрес имени вместо закрытого ``bad_ip``; пустой ip — не нашлось."""
    if resolve is None:
        resolve = _dns_answers
    if neighbours is None:
        from hosts.address_scan import neighbours as _neighbours

        def neighbours(known: list[str]) -> list[str]:
            return _neighbours(known, limit=NEIGHBOURS_LIMIT)

    if sweep is None:
        from hosts.address_probe import sweep as _sweep

        sweep = _sweep
    if probe is None:
        from hosts.address_probe import ALIVE, check_address

        def probe(ip: str, name: str) -> bool:
            return check_address(ip, name).verdict == ALIVE

    bad = str(bad_ip or "").strip()
    v4 = ":" not in bad
    answers = [ip for ip in resolve(host) if ip != bad and (":" not in ip) == v4]
    candidates = list(dict.fromkeys([*answers, *_same_subnet(bad), *neighbours([bad, *answers])]))
    candidates = [ip for ip in candidates if ip != bad]
    if not candidates:
        return Fallback(host, bad)
    accepted = sweep(candidates)
    counts = {"answers": len(answers), "candidates": len(candidates), "accepted": len(accepted)}
    # адреса из DNS — первыми: это адреса самого сайта; соседи — по скорости соединения
    ordered = [ip for ip in answers if ip in accepted] + sorted(
        (ip for ip in accepted if ip not in answers), key=lambda ip: accepted[ip]
    )
    tried = 0
    for ip in ordered[:PROBE_LIMIT]:
        tried += 1
        if probe(ip, host):
            return Fallback(host, bad, ip, tried, **counts)
    return Fallback(host, bad, "", tried, **counts)


def _cert_names(ip: str, *, timeout: float = 4.0) -> list[str]:
    """Имена из сертификата сервера (без имени в приветствии): кого этот адрес обслуживает."""
    import os
    import socket
    import ssl
    import tempfile

    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((ip, 443), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=None) as tls:
                der = tls.getpeercert(binary_form=True)
    except (OSError, ssl.SSLError):
        return []
    decode = getattr(getattr(ssl, "_ssl", None), "_test_decode_cert", None)
    if not der or decode is None:
        return []
    fd, path = tempfile.mkstemp(suffix=".pem")
    try:
        os.write(fd, ssl.DER_cert_to_PEM_cert(der).encode("ascii"))
        os.close(fd)
        info = decode(path)
    except Exception:
        return []
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return [str(value) for kind, value in info.get("subjectAltName", ()) if kind == "DNS"]


def names_on_closed_address(
    bad_ip: str,
    *,
    sweep: Callable[[list[str]], dict[str, float]] | None = None,
    cert_names: Callable[[str], list[str]] | None = None,
    resolve: Callable[[str], list[str]] | None = None,
    limit: int = PROBE_LIMIT,
) -> list[str]:
    """Имена сайта на закрытом адресе, когда браузер спросил его сам (Chrome с DoH: в кэше DNS Windows имени нет).

    Соседи той же подсети обычно обслуживают тот же сайт или сайты того же владельца: их сертификат называет
    имена, и имя подходит, если DNS-серверы ведут его как раз на закрытый адрес (pornhub 2026-12-18: соседний
    66.254.114.40 с *.pornhub.com, 66.254.114.39 с tube8.com; www.pornhub.com — на закрытый 66.254.114.41)."""
    if sweep is None:
        from hosts.address_probe import sweep as _sweep

        sweep = _sweep
    cert_names = cert_names or _cert_names
    resolve = resolve or _dns_answers
    bad = str(bad_ip or "").strip()
    accepted = sweep(_same_subnet(bad))
    found: list[str] = []
    tried: set[str] = set()
    for ip in sorted(accepted, key=lambda ip: accepted[ip])[:limit]:
        for name in cert_names(ip):
            base = name[2:] if name.startswith("*.") else name
            for candidate in ([f"www.{base}", base] if name.startswith("*.") else [base]):
                key = candidate.casefold()
                if key in tried or "*" in key:
                    continue
                tried.add(key)
                if bad in resolve(candidate):
                    found.append(candidate)
        if found:
            break
    return found


def apply_fallback(found: Fallback, *, write: Callable[[str, str], bool] | None = None, flush: Callable[[], object] | None = None) -> bool:
    """Записать найденный адрес в hosts на сутки и очистить кэш DNS Windows."""
    if not found.ip:
        return False
    if write is None:
        from hosts.address_fallback_block import set_entry

        def write(name: str, ip: str) -> bool:
            return set_entry(name, ip)

    if flush is None:
        from dns.commands import flush_dns_cache

        flush = flush_dns_cache
    if not write(found.host, found.ip):
        return False
    try:
        flush()
    except Exception:
        pass
    return True


NEUTRAL_NAME = "example.com"


# адреса, которые в России открыты всегда (Яндекс, ВКонтакте, Cloudflare): если и они не принимают соединение,
# молчит не адрес сайта, а сеть человека
CONTROL_ADDRESSES = ("77.88.55.242", "87.240.132.78", "1.1.1.1")


@dataclass(frozen=True, slots=True)
class AddressProbe:
    """Где именно не проходит соединение с адресом (проба по уровням, владелец 2026-12-20).

    verdict: «ip_banned» — на подключение TCP нет ответа, а контрольные адреса отвечают: адрес закрыт по IP;
    «net_down» — молчат и контрольные адреса: лежит сеть, адрес ни при чём; «sni_block» — адрес принимает
    подключение и отвечает TLS на чужое имя (отказ сервера тоже ответ): режут имя сайта, нужна стратегия;
    «tls_silent» — подключение принято, а на TLS с чужим именем тишина: TLS к адресу режут целиком.
    Пинг только для журнала: закрытый адрес бывает пингуется (animego.org), открытый бывает молчит."""

    verdict: str
    tcp_ms: int = -1  # время ответа на подключение, -1 — ответа нет
    ping: bool | None = None
    tls: str = ""  # «ok», «refused» (ответ-отказ сервера), «silent»


def _tcp_ms(ip: str, port: int, timeout: float, connect) -> int:
    import time

    started = time.monotonic()
    try:
        with connect((ip, port), timeout):
            return max(0, int((time.monotonic() - started) * 1000))
    except (OSError, ValueError):
        return -1


def _neutral_tls(ip: str, port: int, timeout: float, connect) -> str:
    import socket
    import ssl

    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with connect((ip, port), timeout) as raw:
            raw.settimeout(timeout)
            with context.wrap_socket(raw, server_hostname=NEUTRAL_NAME):
                return "ok"
    except (ssl.SSLEOFError, socket.timeout, TimeoutError):
        return "silent"
    except ssl.SSLError:
        return "refused"
    except ConnectionResetError:
        # сброс посреди приветствия: так отказывают незнакомому имени серверы Facebook (31.13.72.53 2026-12-20)
        return "refused"
    except (OSError, ValueError):
        return "silent"


def _ping(ip: str) -> bool | None:
    import subprocess
    import sys

    if sys.platform != "win32":
        return None
    try:
        done = subprocess.run(["ping", "-n", "1", "-w", "1000", ip], capture_output=True, timeout=3,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return None


# «закрыт по IP» — только если подключение молчит и через эту паузу: на ПК владельца 2026-12-20 01:22:57 три адреса
# (8.8.4.4, 94.140.14.14 и 193.168.47.247, по которому sing-box в ту же секунду получал ответы) замолчали на несколько
# секунд разом, проба через 5 с назвала все три закрытыми, а минуту спустя все три отвечали
RECHECK_AFTER_S = 15.0


def probe_address(ip: str, *, port: int = 443, timeout: float = 3.0, connect=None, ping=_ping,
                  control: tuple[str, ...] = CONTROL_ADDRESSES, control_port: int = 443,
                  recheck_after: float = RECHECK_AFTER_S, sleep=None) -> AddressProbe:
    """Проба закрытого на вид адреса по уровням: подключение TCP (две попытки), контрольные адреса,
    TLS с чужим именем, пинг для журнала. Вывод «закрыт по IP» только когда TCP молчит, а сеть жива."""
    import socket

    if connect is None:
        def connect(address, wait):
            return socket.create_connection(address, timeout=wait)
    pinged = ping(ip) if ping else None
    tcp = _tcp_ms(ip, port, timeout, connect)
    if tcp < 0:
        tcp = _tcp_ms(ip, port, timeout, connect)
    if tcp < 0 and recheck_after > 0:
        import time

        (sleep or time.sleep)(recheck_after)
        tcp = _tcp_ms(ip, port, timeout, connect)
    if tcp < 0:
        alive = any(_tcp_ms(address, control_port, timeout, connect) >= 0 for address in control if address != ip)
        return AddressProbe("ip_banned" if alive else "net_down", -1, pinged)
    tls = _neutral_tls(ip, port, timeout + 1.0, connect)
    return AddressProbe("tls_silent" if tls == "silent" else "sni_block", tcp, pinged, tls)


def needless_entries(rows: dict, *, resolve=None, probe=None, is_home=None, limit: int = 3) -> list[str]:
    """Имена блока запасных адресов hosts, которым запасной адрес не нужен: родной адрес имени не закрыт.

    Владелец 2026-12-20: «зачем добавлять ip-адреса в файл, если на самом деле их можно не добавлять — это принцип
    минимальных изменений». Строка остаётся, только если все проверенные родные адреса закрыты по IP (или нет
    сети — тогда ничего не решить); родной адрес на сети российского сервиса не закрывают вовсе (iv.okcdn.ru
    получил «запасной адрес» на ПК владельца 2026-12-19)."""
    if resolve is None:
        resolve = _dns_answers
    if probe is None:
        probe = probe_address
    needless: list[str] = []
    for name, value in rows.items():
        fallback = str(value[0] if isinstance(value, (tuple, list)) else value)
        v4 = ":" not in fallback
        originals = [ip for ip in resolve(name) if ip != fallback and (":" not in ip) == v4][:limit]
        if not originals:
            continue  # родных адресов не узнать: строка доживёт свои сутки
        if is_home is not None and any(is_home(ip) for ip in originals):
            needless.append(name)
            continue
        verdicts = [probe(ip).verdict for ip in originals]
        if any(verdict not in ("ip_banned", "net_down") for verdict in verdicts):
            needless.append(name)
    return needless
