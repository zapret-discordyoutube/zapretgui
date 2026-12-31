"""События частей программы для автоотчётов: запуск пресетов, DNS, hosts (владелец 2026-12-21: «логи не только для
оркестратора, но и для других режимов, хостов, DNS, пресетов — чтобы искать ошибки быстрее»).

Здесь решается, что именно уходит и в каком виде; места в программе зовут одну функцию. Всё уходит через
reports.public.submit_feature: одинаковые события за 10 минут — одна строка со счётчиком, по провайдеру (ASN) их
складывает сервер (zr-report features). Причины приводятся к общему виду — без чисел, адресов и путей, — иначе одна и
та же причина у разных людей разошлась бы на тысячи строк.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b(?:[0-9a-f]{1,4}:){4,7}[0-9a-f]{1,4}\b|\b[0-9a-f:]*::[0-9a-f:]*", re.I)
_PATH = re.compile(r"(?i)\b[a-z]:[\\/][^\s'\")]*")
_DIGITS = re.compile(r"\d+")
_lock = threading.Lock()
_last_start: dict = {}


def _submit(area: str, name: str, result: str = "", *, ms: float = 0.0, **fields) -> None:
    try:
        from reports.public import submit_feature

        submit_feature(area, name, result, ms=ms, **fields)
    except Exception:
        pass  # отчёты не должны мешать программе


def reason_of(text: str) -> str:
    """Причина без чисел, адресов и путей — одна строка для всех, у кого она та же."""
    line = str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""
    line = _PATH.sub("<path>", _IP.sub("<ip>", line))
    return _DIGITS.sub("#", line)[:80]


def preset_label(selected_mode) -> str:
    """Имя встроенного пресета (папка *_builtin) или «user»: свои пресеты людей называются как угодно."""
    if not isinstance(selected_mode, dict):
        return ""
    path = str(selected_mode.get("preset_path") or "").strip()
    if not path:
        return ""
    parts = Path(path.replace("\\", "/"))
    return parts.stem[:80] if parts.parent.name.lower().endswith("_builtin") else "user"


def garbage_slow(kind: str, ms: float) -> None:
    """Сборка мусора Python держала окно заметно долго: «full» — обход всех объектов, «new» — только новых (main.gui_garbage)."""
    _submit("ui", "garbage", kind, ms=ms)


SLOW_COMMAND_MS = 3000.0


def command(name: str, *, failed: bool, error: str = "", ms: float = 0.0, long: bool = False, broken: bool = False) -> None:
    """Команда — это и есть кнопка окна (cli.dispatcher): что не вышло (fail), на чём упала программа (broken) и что думало
    дольше трёх секунд (slow; долгие проверки не в счёт). Удачные не уходят: их тысячи, а людей с этой версией база знает."""
    name = name.replace(" ", ".")  # имён с пробелами сервер не берёт
    if failed:
        _submit("command", name, "broken" if broken else "fail", ms=ms, reason=reason_of(error) or "unknown")
    elif not long and ms >= SLOW_COMMAND_MS:
        _submit("command", name, "slow", ms=ms)


def _after_bucket(seconds: float) -> str:
    for limit, label in ((60, "<1m"), (300, "<5m"), (1800, "<30m"), (7200, "<2h")):
        if seconds < limit:
            return label
    return ">2h"


def launch(method: str, selected_mode, *, success: bool, error: str = "", seconds: float = 0.0,
           autostart: bool = False, now: float | None = None) -> None:
    """Итог запуска обхода в любом режиме; смена пресета — отдельное событие «switch» (с какого, на какой, через сколько:
    быстрые смены подсказывают, какие пресеты у провайдера не работают)."""
    method = str(method or "").strip().lower() or "unknown"
    preset = preset_label(selected_mode)
    fields = {"preset": preset, "autostart": bool(autostart)}
    if not success:
        fields["reason"] = reason_of(error) or "unknown"
    _submit("launch", method, "ok" if success else "fail", ms=max(0.0, seconds) * 1000, **fields)
    if not success:
        return
    moment = time.time() if now is None else now
    with _lock:
        previous = dict(_last_start)
        _last_start.update(method=method, preset=preset, at=moment)
    if previous and (previous.get("method"), previous.get("preset")) != (method, preset):
        _submit("launch", "switch", method, **{"from": f"{previous.get('method')}:{previous.get('preset')}",
                                               "to": f"{method}:{preset}",
                                               "after": _after_bucket(moment - float(previous.get("at") or moment))})


_ZAPRET_DNS_OK = {"сервер переехал": "moved", "сменился посредник": "relay", "адрес не изменился": "same"}


_DOH_SILENT = re.compile(r"не ответил:\s*([^.;]+)")


def zapret_dns(detail: str, *, changed: bool = False, relay_changed: bool = False) -> None:
    """Свой сервер Zapret DNS у этого провайдера: найден ли и отвечает ли (dns.zapret_dns_server.refresh)."""
    text = str(detail or "").strip()
    result = _ZAPRET_DNS_OK.get(text)
    if result is not None:
        _submit("dns", "zapret_dns", result)
        return
    # «Сервер … найден (адреса), но на запрос DoH не ответил: сервер молчит. Проверьте …» — главное в конце фразы, а
    # 80 знаков начала уходили на адреса (первые отчёты 2026-12-21: «…не ответил: се»)
    silent = _DOH_SILENT.search(text)
    reason = f"DoH не ответил: {silent.group(1).strip()}" if silent else reason_of(text)
    _submit("dns", "zapret_dns", "fail", reason=reason_of(reason) or "unknown")


def encrypted_dns(mode: str, server: str, *, success: bool, no_server: bool = False, message: str = "") -> None:
    """Встроенный шифрованный DNS: какой режим и чей сервер ответил, а какой нет и почему."""
    why = re.search(r"не ответил \(([^)]*)\)", str(message or ""))
    reason = "" if success else (why.group(1) if why else "") if no_server else str(message or "")
    _submit("dns", "encrypted", "ok" if success else "silent" if no_server else "fail",
            mode=str(mode)[:20], server=_known_server(server), reason=reason_of(reason))


def dns_spare(result: str, server: str, *, seconds: float = 0.0) -> None:
    """Запасной DNS вместо молчащего Zapret DNS (dns.spare): «on», «back» (ms — сколько он простоял), «failed» или
    «not_needed» — сервер молчит, а Windows имена разбирает сама (второй DNS: роутер по IPv6, другой адаптер), «forgotten» —
    на адаптере уже другой сервер, возвращать нечего."""
    _submit("dns", "spare", result, ms=max(0.0, seconds) * 1000, server=str(server)[:40])


def dns_engine_lost(why: str, *, reset: bool, bypass: bool = True) -> None:
    """Встроенный шифрованный DNS не работает (stopped) или молчит (silent), адаптеры вернулись к автоматическому DNS (dns.engine_watch)."""
    _submit("dns", "engine_lost", why, reset=bool(reset), bypass=bool(bypass))


def hosts_spare_profile(service: str, chosen: str, acting: str, *, working: bool) -> None:
    """Молчащий профиль hosts заменён работающим (on), выбранный вернулся (back) или не отвечает ни один (none) — hosts.profile_health."""
    _submit("hosts", "spare_profile", "on" if acting else "back" if working else "none", service=str(service)[:60], profile=str(chosen), to=str(acting))


def dns_engine_upgrade(server: str, done: bool) -> None:
    """Windows 11: сервер переведён с шифрования Windows на встроенный движок (dns.engine_upgrade)."""
    _submit("dns", "engine_upgrade", "ok" if done else "kept", server=_known_server(server))


def dns_in_use(servers) -> None:
    """Какой DNS стоит на адаптерах с интернетом — раз за запуск: без этого не видно, скольких людей задел молчащий сервер."""
    for server in sorted({str(item) for item in servers or () if str(item)}):
        _submit("dns", "in_use", "", server=server if server in ("auto", "other") else _known_server(server))


def _known_server(name: str) -> str:
    """Имя плитки из каталога; свой сервер человек называет как угодно — наружу уходит «custom»."""
    from dns.dns_providers import DNS_PROVIDERS

    text = str(name or "")
    return text[:40] if not text or any(text in group for group in DNS_PROVIDERS.values()) else "custom"


def provider_dns(changes) -> None:
    """Чужие DNS-серверы: чьи адреса по имени сменились (у этого провайдера их видно иначе, чем в каталоге)."""
    for item in changes or ():
        name = str(getattr(item, "name", "") or "")
        if name and getattr(item, "changed", False):
            _submit("dns", "provider_moved", "", server=name)


def hosts_check(report, *, why: str = "") -> None:
    """Проверка адресов hosts: какие сервисы потеряли адреса, у каких не ответил ни один (hosts.address_engine)."""
    if report is None:
        return
    if not bool(getattr(report, "network", True)):
        _submit("hosts", "address_check", "offline", why=why)
        return
    _submit("hosts", "address_check", "changed" if getattr(report, "changed", False) else "same", why=why)
    for service in dict(getattr(report, "dropped", {}) or {}):
        _submit("hosts", "dropped", "", service=str(service))
    for service in tuple(getattr(report, "silent", ()) or ()):
        _submit("hosts", "silent", "", service=str(service))
    for service in tuple(getattr(report, "released", ()) or ()):
        _submit("hosts", "released", "", service=str(service))


def hosts_switch(result: str, *, services, wanted: dict, reason: str = "", seconds: float = 0.0) -> None:
    """Человек переключил плитку hosts: «ok», «partial» (часть адресов молчит), «refused» (рабочих адресов нет), «fail» или
    «mismatch» — записано, а плитка показывает другое (hosts.commands.apply_hosts_changes)."""
    for service in services or ():
        fields = {"service": str(service), "profile": str(wanted.get(service) or "off")}
        if reason:
            fields["reason"] = reason_of(reason)
        _submit("hosts", "switch", result, ms=max(0.0, seconds) * 1000, **fields)


def hosts_block_lost(count: int) -> None:
    """Включённые плитки выключились без участия человека: блок ZapretGUI из hosts убрала другая программа."""
    _submit("hosts", "block_lost", "", services=str(min(int(count), 10)))


def hosts_stale_row(*, removed: bool, reason: str = "") -> None:
    """В блоке hosts стоял адрес, которого нынешний выбор не пишет: убран ли он сверкой и почему нет (hosts.commands)."""
    _submit("hosts", "stale_row", "removed" if removed else "kept", reason=reason_of(reason))


def dns_stub(name: str, ip: str, *, fixed: bool) -> None:
    """DNS провайдера ведёт сайт на свою заглушку (orchestra.dns_stub): записан ли вместо неё настоящий адрес."""
    _submit("dns", "stub", "fixed" if fixed else "seen", host=str(name)[:80], ip=str(ip))


def refused_certificate(name: str, ip: str, cert: str, *, cert_for: str = "", by_hosts: bool = False) -> None:
    """Браузер отверг сертификат сайта, стратегии ни при чём (orchestra.certificate_check): чей он и не строка ли hosts виновата."""
    _submit("site", "certificate", cert or "unknown", host=str(name)[:80], ip=str(ip), cert_for=str(cert_for)[:80], by_hosts=int(by_hosts))


def foreign_winws(result: str, *, autostart: bool, service: bool, build: str = "") -> None:
    """Чужой winws рядом с Zapret (winws_runtime.runtime.foreign_winws): «seen», «closed», «failed» или «returns» (снова и снова запускает другая программа), служба ли он и вернётся ли сам; build — какая это сборка (build_kind)."""
    _submit("conflict", "foreign_winws", result, service=int(service), autostart=int(autostart), build=str(build)[:80])


def dead_hosts_address(names, ip: str) -> None:
    """Адрес, на который ведёт hosts, не отвечает на соединение (оркестратор, orchestra.address_guard)."""
    names = [str(n) for n in (names or ()) if str(n)]
    _submit("hosts", "dead_address", "", host=names[0] if names else "", ip=str(ip or ""))


__all__ = ["command", "dead_hosts_address", "dns_engine_lost", "dns_engine_upgrade", "dns_in_use", "dns_stub", "dns_spare", "foreign_winws", "hosts_block_lost", "hosts_check", "hosts_spare_profile", "hosts_stale_row", "hosts_switch", "launch", "preset_label", "provider_dns", "reason_of", "refused_certificate", "zapret_dns"]
