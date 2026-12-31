"""Фоновая проверка блока hosts «Запасные адреса»: строки живут, пока они нужны, и ни минутой дольше.

Строку в блок пишут оркестратор (закрытый адрес сайта, orchestra.address_fallback) и BlockCheck (кнопка «Записать
в hosts» после подбора, blockcheck.hosts_suggestion). Каждая строка записана на сутки — но сайт должен открываться
постоянно (владелец 2026-12-20: «через день подключение сломается, а нужно, чтобы работало постоянно: программа должна
постоянно эти адреса мониторить и добавлять или удалять — отдельный нормальный фоновый модуль»).

Раз в полчаса, при запуске программы и при запуске оркестратора, для каждой строки:

1. родные адреса имени — по ответам эталонных DNS-серверов (без запасного) и закрытые адреса, вместо которых строку
   записали (remember_original): эталоны бывают отдают только сам запасной адрес; до шести;
2. проба по уровням (address_fallback.probe_address). Все родные адреса отвечают — строка не нужна и уходит: в hosts
   только то, без чего сайт не открыть (владелец 2026-12-20, «принцип минимальных изменений»). Адрес российского
   сервиса не закрывают — строка тоже уходит;
3. хоть один родной адрес закрыт (по IP или TLS к нему режут целиком): DNS может отдать браузеру как раз его
   (у 7tv.io закрыт один адрес из пяти) — проверяется запасной адрес с именем сайта. Отвечает —
   строка продлевается на сутки, когда до конца срока меньше RENEW_BEFORE (так hosts пишется не чаще двух раз в
   сутки). Не отвечает — ищется другой рабочий адрес (address_fallback.find_alternative), и строка меняется на него;
4. нет сети или ответа DNS — ничего не решается, строка остаётся как есть.

Строки с вышедшим сроком тоже проверяются: компьютер мог быть выключен дольше суток, а сайт закрыт по-прежнему.
Если строка не нужна или не проверилась, при следующей записи блока она уходит сама (address_fallback_block).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from log.log import log
from utils.hidden_errors import hidden_error

__all__ = ["CHECK_EVERY_S", "RENEW_BEFORE", "WatchReport", "check", "decide", "remember_original", "run", "stored_originals"]

CHECK_EVERY_S = 30 * 60
RENEW_BEFORE = timedelta(hours=12)
# приговоры пробы, при которых родной адрес закрыт (net_down — сети нет, решать нечего)
_CLOSED = ("ip_banned", "tls_silent", "redirected")

DROP, CLOSED, UNKNOWN, OFFLINE = "drop", "closed", "unknown", "offline"


def _originals_path() -> str:
    import os

    from config.runtime_layout import APPLICATION_PATHS

    return os.path.join(str(APPLICATION_PATHS.user_dir), "orchestra", "fallback-originals.json")


def stored_originals(path: str | None = None) -> dict[str, list[str]]:
    """Имя → закрытые адреса, вместо которых записан запасной: эталонные DNS бывают отдают только сам запасной адрес
    (ru.wikipedia.org из США — один адрес на регион, e2e win10 2026-12-20), и родной иначе не узнать."""
    import json

    try:
        with open(path or _originals_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): [str(ip) for ip in v][:6] for k, v in data.items() if isinstance(v, list)}
    except (OSError, ValueError, AttributeError):
        return {}


def remember_original(name: str, bad: str, *, path: str | None = None) -> bool:
    """Запомнить закрытый адрес имени (его пишут apply_fallback и кнопка «Записать в hosts»)."""
    import json
    import os

    name, bad = str(name or "").strip().lower(), str(bad or "").strip()
    if not name or not bad:
        return False
    target = path or _originals_path()
    data = stored_originals(target)
    known = [ip for ip in data.get(name, []) if ip != bad]
    data[name] = [bad, *known][:6]
    try:
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, target)
    except OSError:
        return False
    return True


@dataclass(slots=True)
class WatchReport:
    checked: int = 0
    renewed: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    replaced: dict[str, str] = field(default_factory=dict)
    kept: list[str] = field(default_factory=list)
    offline: bool = False


def decide(name: str, fallback: str, *, resolve, probe, is_home=None, redirected=frozenset(), limit: int = 6,
           known: list[str] | None = None, stubs=frozenset()) -> tuple[str, list[str]]:
    """``stubs`` — заглушки провайдера (orchestra.dns_stub): они отвечают, но сайта там нет. Нужна ли строка: CLOSED — хоть один родной адрес закрыт (браузер может попасть на него: у 7tv.io закрыт один
    адрес из пяти, 2026-12-20); DROP — все родные адреса открыты; UNKNOWN — не узнать; OFFLINE — нет сети."""
    if stubbed := [ip for ip in known or () if ip in stubs]:
        return CLOSED, stubbed  # DNS провайдера ведёт имя на заглушку: без строки браузер попал бы туда
    v4 = ":" not in str(fallback)
    originals = list(dict.fromkeys(ip for ip in [*resolve(name), *(known or [])] if ip != fallback and (":" not in ip) == v4))[:limit]
    if not originals:
        return UNKNOWN, []
    if is_home is not None and any(is_home(ip) for ip in originals):
        return DROP, originals
    # адрес, который движок оркестратора уже подменяет рабочим, проба увидит открытым: он закрыт
    verdicts = ["redirected" if ip in redirected else probe(ip).verdict for ip in originals]
    if all(verdict == "net_down" for verdict in verdicts):
        return OFFLINE, originals
    closed = [ip for ip, verdict in zip(originals, verdicts) if verdict in _CLOSED]
    if closed:
        return CLOSED, closed
    if any(verdict == "net_down" for verdict in verdicts):
        return UNKNOWN, originals
    return DROP, originals


def check(
    *,
    now: datetime | None = None,
    read: Callable[[], str | None] | None = None,
    resolve: Callable[[str], list[str]] | None = None,
    probe=None,
    alive: Callable[[str, str], bool] | None = None,
    search: Callable[[str, str], str] | None = None,
    is_home=None,
    redirected=frozenset(),
    apply: Callable[..., bool] | None = None,
    originals: dict[str, list[str]] | None = None,
    stubs=frozenset(),
) -> WatchReport:
    from hosts.address_fallback_block import entries

    moment = now or datetime.now()
    if read is None:
        from hosts.hosts import safe_read_hosts_file

        read = safe_read_hosts_file
    rows = entries(read() or "")
    report = WatchReport()
    if not rows:
        return report
    if resolve is None or probe is None or alive is None or search is None:
        from orchestra import address_fallback

        resolve = resolve or address_fallback._dns_answers
        probe = probe or address_fallback.probe_address
        if alive is None:
            from hosts.address_probe import ALIVE, check_address

            def alive(ip: str, name: str) -> bool:
                return check_address(ip, name).verdict == ALIVE

        if search is None:
            def search(name: str, bad: str) -> str:
                return address_fallback.find_alternative(name, bad).ip

    if originals is None:
        originals = stored_originals()
    keep: dict[str, str] = {}
    drop: set[str] = set()
    for name, (fallback, until) in sorted(rows.items()):
        report.checked += 1
        state, closed = decide(name, fallback, resolve=resolve, probe=probe, is_home=is_home, redirected=redirected,
                               known=originals.get(name), stubs=stubs)
        if state == OFFLINE:
            report.offline = True
            break  # нет сети: ничего не решается, ни для этой строки, ни для следующих
        if state == UNKNOWN:
            report.kept.append(name)
            continue
        if state == DROP:
            drop.add(name)
            report.dropped.append(name)
            continue
        if alive(fallback, name):
            if until - moment < RENEW_BEFORE:
                keep[name] = fallback
                report.renewed.append(name)
            else:
                report.kept.append(name)
            continue
        other = search(name, closed[0]) if closed else ""
        if other and other != fallback:
            keep[name] = other
            report.replaced[name] = other
        else:
            report.kept.append(name)
    if keep or drop:
        if apply is None:
            from hosts.address_fallback_block import apply_watch as apply
        apply(keep, drop, now=moment)
    return report


def _redirected_now() -> frozenset[str]:
    try:
        import os

        from config.runtime_layout import APPLICATION_PATHS
        from orchestra.address_redirect import active

        return frozenset(bad for bad, _good in active(os.path.join(str(APPLICATION_PATHS.user_dir), "orchestra", "redirects.json")))
    except Exception:
        hidden_error()
        return frozenset()


def _home_test():
    try:
        from config.runtime_layout import APPLICATION_PATHS
        from orchestra.home_networks import load as load_home

        return load_home(APPLICATION_PATHS.shipped_lists_dir / "ipset-ru-white.txt").contains
    except Exception:
        hidden_error()
        return None


def run(reason: str = "") -> WatchReport | None:
    """Одна проверка в фоне (не во время проверки по кнопке); итог — в журнал, при изменениях кэш DNS очищается."""
    try:
        from utils.probe_gate import user_run_active

        if user_run_active():
            return None
        from orchestra.dns_stub import known_stubs

        report = check(is_home=_home_test(), redirected=_redirected_now(), stubs=known_stubs())
    except Exception as e:
        log(f"Запасные адреса hosts: проверка не удалась: {e}", "DEBUG")
        return None
    parts = []
    if report.renewed:
        parts.append("продлены на сутки — родной адрес всё ещё закрыт: " + ", ".join(report.renewed))
    if report.replaced:
        parts.append("запасной адрес перестал отвечать, взят другой: " + ", ".join(f"{n} → {ip}" for n, ip in report.replaced.items()))
    if report.dropped:
        parts.append("убраны — родной адрес снова открыт: " + ", ".join(report.dropped))
    if parts:
        log("Запасные адреса hosts" + (f" ({reason})" if reason else "") + ": " + "; ".join(parts), "INFO")
    if report.replaced or report.dropped:
        try:
            from dns.commands import flush_dns_cache

            flush_dns_cache()
        except Exception:
            hidden_error()
    return report
