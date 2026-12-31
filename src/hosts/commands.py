from __future__ import annotations

import threading
from dataclasses import replace

from hosts.state import HostsApplyResult, HostsCommandResult, HostsFileText
from utils.hidden_errors import hidden_error


def read_hosts_file():
    from hosts.hosts import safe_read_hosts_file

    return safe_read_hosts_file()


def write_hosts_file(content):
    from hosts.hosts import safe_write_hosts_file

    return safe_write_hosts_file(content)


def restore_hosts_permissions() -> HostsCommandResult:
    from hosts.hosts import restore_hosts_permissions as _restore_hosts_permissions

    success, message = _restore_hosts_permissions()
    return HostsCommandResult(success=bool(success), message=str(message or ""))


def create_hosts_manager(status_callback=None):
    from hosts.hosts import HostsManager

    return HostsManager(status_callback=status_callback)


_OFF_PROFILES = ("", "off", "откл", "откл.", "0", "false")
# Сколько секунд верить ответу живого адреса; «мёртв» и «не узнали» перепроверяются всегда.
_ALIVE_CACHE_S = 600.0
_PROBE_CACHE: dict[tuple[str, str, str], tuple[float, object]] = {}
# Проверки не идут одновременно: фоновая, начатая со старым выбором, иначе затёрла бы
# набор, который только что собрала проверка по нажатию тумблера.
_CHECK_LOCK = threading.Lock()
# Запись блока и сохранение выбора — одно целое: сверка, начатая фоновой проверкой, иначе могла
# бы прочитать прежний выбор и записать его поверх только что нажатого тумблера.
_WRITE_LOCK = threading.Lock()


def hosts_write_lock() -> threading.Lock:
    """Замок записи hosts: тот, под которым страница Hosts пишет свой блок.

    Остальным, кто читает hosts, правит текст и пишет обратно (Telegram Proxy,
    блокировки MAX и госСМИ), нужно держать тот же замок на всё чтение и запись:
    иначе фоновая сверка блока Hosts успевала бы вписаться между их чтением и
    записью, и запись возвращала бы файл к тексту до сверки.
    """
    return _WRITE_LOCK
# Набор адресов до последней фоновой проверки. Если новые адреса записать не удалось, набор
# возвращается к прежнему: он должен описывать то, что на самом деле стоит в hosts.
_OVERLAY_BEFORE_REFRESH: dict | None = None


def _fresh_addresses(host: str, want_ipv6: bool) -> list[str]:
    """Адреса имени по шифрованному DNS: обычному ответу для таких имён в России верить нельзя."""
    from utils.dns_reference import reference_ask
    from utils.dns_wire import TYPE_A, TYPE_AAAA
    from utils.socket_cancel import SocketCancel

    ask = reference_ask(SocketCancel(), timeout_s=3.0)
    found: list[str] = []
    for rtype in (TYPE_A, TYPE_AAAA) if want_ipv6 else (TYPE_A,):
        answer = ask(host, rtype)
        if answer is not None:
            found.extend(answer.values(rtype))
    return found


def check_addresses(selection: dict[str, str] | None = None, *, why, recheck=None, accused=(), silent=()):
    """Умный движок: проверяет адреса включённых сервисов и запоминает рабочие (hosts.address_engine).

    ``selection`` — выбор «сервис → профиль»; None — сохранённый выбор. ``why`` — повод
    (``utils.probe_gate.Why``): ``USER`` — человек только что переключил сервис, мёртвый адрес
    убирается сразу; ``SCHEDULE`` — плановая проверка, только первые адреса, поиск лишь при беде.
    ``recheck`` — названия сервисов, которые проверить сейчас (None — все включённые); ``accused`` — адреса,
    до которых программа человека только что не смогла соединиться; ``silent`` — адреса, которые эта же запись
    только что спросила и не дождалась: второй раз их не ждут.
    Сам файл hosts здесь не меняется: его переписывает refresh_applied_selection, если
    проверенные адреса отличаются от записанных.
    """
    with _CHECK_LOCK:
        report = _check_addresses(selection, why=why, recheck=recheck, accused=accused, silent=silent)
        if selection is None and report is not None and report.network:
            moved = _find_working_profiles(recheck=recheck)
            if moved:
                # у этих сервисов в файл идёт другой профиль: его адреса проверяются так же, как после щелчка человека
                from utils.probe_gate import Why

                again = _check_addresses(None, why=Why.USER, recheck=moved, accused=(), silent=())
                report = replace(report, changed=True, added={**dict(again.added), **dict(report.added)})
        return report


def retry_silent_profiles() -> bool:
    """Раз в час между большими проверками: не ожил ли выбранный профиль или хоть один из остальных. True — hosts переписан."""
    from hosts.relay_check import internet_reachable
    from utils.probe_gate import Why

    with _CHECK_LOCK:
        if not internet_reachable():
            return False
        moved = _find_working_profiles()
        if moved:
            _check_addresses(None, why=Why.USER, recheck=moved, accused=(), silent=())
    return bool(moved) and bool(refresh_applied_selection().changed)


def _find_working_profiles(*, recheck=None, force=()) -> set[str]:
    """Сервисы, у которых сменился действующий профиль (hosts.profile_health). Спрашиваются только те, где выбранный профиль не
    дал ни одного адреса, те, что уже стоят на замене, и названные в ``force``: у остальных всё работает, и сеть не трогается."""
    from hosts import address_engine, profile_dns, profile_health, proxy_domains
    from hosts.address_probe import ALIVE, check_address
    from hosts.catalog_overlay import LEFT_OUT

    chosen = {**load_user_selection(), **dict(force)}
    catalog = proxy_domains.load_shipped_catalog()
    direct = proxy_domains.get_services_profile_index().get("direct_profile")
    profiles = [profile_id for profile_id in proxy_domains.get_dns_profiles() if profile_id != direct]
    overlay = proxy_domains.get_engine_overlay().get("services") or {}
    health = profile_health.load()
    wanted = {}
    for name, profile in chosen.items():
        if profile not in profiles or (recheck is not None and name not in recheck):
            continue
        written = profile_health.acting_selection({name: profile}, health)[name]
        rows = (overlay.get(catalog.service_id_by_name.get(name, "")) or {}).get(written)
        silent = bool(rows) and all(address == LEFT_OUT for _host, address in rows)
        if silent or name in force or (name in health and health[name].chosen == profile and health[name].acting):
            wanted[name] = profile
    if not wanted:
        return set()
    return profile_health.settle(chosen, profile_health.examine(
        wanted,
        rows_of=lambda name, profile_id: address_engine._profile_rows(catalog, name, profile_id),
        profiles=profiles,
        relays={str(item).strip().lower() for item in proxy_domains.relay_addresses_of(catalog)},
        ask=profile_dns.ask_profile,
        alive=lambda address, host: check_address(address, host).verdict == ALIVE,
    ))


def _acting(selection: dict[str, str]) -> dict[str, str]:
    """Что на самом деле пишется в hosts: молчащие профили заменены работающими (hosts.profile_health)."""
    from hosts.profile_health import acting_selection

    return acting_selection(selection)


def _check_addresses(selection: dict[str, str] | None, *, why, recheck, accused, silent):
    global _OVERLAY_BEFORE_REFRESH
    import time

    from hosts import address_engine, profile_dns, proxy_domains
    from hosts.address_probe import ALIVE, DEAD, NO_ANSWER, Probe, check_address, sweep
    from hosts.ipv6_detection import is_ipv6_available
    from hosts.relay_check import internet_reachable
    from log.log import log

    chosen = _acting(load_user_selection() if selection is None else dict(selection or {}))
    active = {
        name: profile.strip()
        for name, profile in chosen.items()
        if isinstance(name, str) and isinstance(profile, str) and profile.strip().lower() not in _OFF_PROFILES
    }
    already_silent = {str(address).strip().lower() for address in silent}
    complained = {str(address).strip().strip("[]").lower() for address in accused}

    def _probe(address: str, host: str, front: str):
        if address in already_silent:
            return Probe(DEAD, reason=NO_ANSWER)
        # Адрес, который ответил несколько минут назад, заново не проверяется: иначе каждое
        # переключение любого тумблера перепроверяло бы все включённые сервисы.
        key = (address, host, front)
        cached = _PROBE_CACHE.get(key)
        # на адрес только что пожаловался браузер: прошлый удачный ответ этого не опровергает
        if cached is not None and address.lower() not in complained and time.monotonic() - cached[0] < _ALIVE_CACHE_S:
            return cached[1]
        result = check_address(address, host, front=front)
        if result.verdict == ALIVE:
            _PROBE_CACHE[key] = (time.monotonic(), result)
        else:
            _PROBE_CACHE.pop(key, None)
        return result

    started = time.monotonic()
    previous = proxy_domains.get_engine_overlay()
    catalog = proxy_domains.load_shipped_catalog()
    overlay, report = address_engine.check_selection(
        active,
        catalog=catalog,
        previous=previous,
        relays=proxy_domains.relay_addresses_of(catalog),
        probe=_probe,
        resolve=_fresh_addresses,
        # Свежие посредники профиля — у DNS-сервера самого профиля (hosts.profile_dns).
        profile_resolve=profile_dns.ask_profile,
        network_ok=internet_reachable,
        ipv6=bool(is_ipv6_available()),
        why=why,
        recheck=recheck,
        accused=accused,
        sweep=sweep,
    )
    if overlay is not None:
        if selection is None and report.changed:
            _OVERLAY_BEFORE_REFRESH = previous
        proxy_domains.set_engine_overlay(overlay)
    text = describe_address_check(report)
    took = f"{time.monotonic() - started:.1f} с"
    log(f"Hosts, проверка адресов: проверено {report.checked} за {took}, изменилось: {report.changed}. {text}".strip(), "INFO")
    from reports import features

    features.hosts_check(report, why=str(getattr(why, "value", why) or ""))
    return report


def describe_address_check(report) -> str:
    """Что нашла проверка адресов — одной-двумя фразами для человека. Пусто — сказать нечего."""
    if report is None or not report.network:
        return ""
    parts: list[str] = []
    if report.added:
        parts.append("Взяты свежие адреса: " + ", ".join(_short(name) for name in report.added) + ".")
    if report.dropped:
        parts.append("Неработающие адреса убраны: " + ", ".join(_short(name) for name in report.dropped) + ".")
    if report.released:
        parts.append(
            "DNS-сервер профиля больше не ведёт через посредника: "
            + ", ".join(_short(name) for name in report.released)
            + " — эти имена убраны из hosts, сайт идёт обычным путём."
        )
    if report.silent:
        parts.append(
            "Ни один адрес не ответил: " + ", ".join(_short(name) for name in report.silent) + " — оставлены прежние адреса."
        )
    return " ".join(parts)


def _short(service_name: str) -> str:
    """Название сервиса без пояснения в скобках."""
    return str(service_name).split(" (", 1)[0]


def refresh_applied_selection(hosts_manager=None) -> HostsCommandResult:
    """При запуске переписывает уже применённый блок hosts, если каталог сменил адреса."""
    from hosts.proxy_domains import get_all_services, has_saved_user_hosts_selection
    from log.log import log

    if not get_all_services():
        # Каталог не загрузился (база отклонена, нет файла): выбор прочитался бы пустым,
        # и блок переписался бы пустым — молча стёрлись бы все записи человека. Ждём каталога.
        return HostsCommandResult(success=False, message="каталог hosts не загрузился — блок не трогается")
    manager = hosts_manager or create_hosts_manager(
        status_callback=lambda message: log(f"Hosts при запуске: {message}", "DEBUG")
    )
    with _WRITE_LOCK:
        changed, reason = manager.refresh_applied_service_selection(
            _acting(load_user_selection()),
            has_saved_selection=has_saved_user_hosts_selection(),
        )
    _settle_overlay_after_refresh(write_failed=bool(getattr(manager, "refresh_write_failed", False)))
    return HostsCommandResult(success=True, message=reason, changed=bool(changed))


def _settle_overlay_after_refresh(*, write_failed: bool) -> None:
    """После сверки hosts: если новые адреса записать не удалось, вернуть набор, который записан."""
    global _OVERLAY_BEFORE_REFRESH
    from hosts import proxy_domains
    from log.log import log

    with _CHECK_LOCK:
        before, _OVERLAY_BEFORE_REFRESH = _OVERLAY_BEFORE_REFRESH, None
        if write_failed and before is not None:
            proxy_domains.set_engine_overlay(before)
            # почему файл не записался, уже сказал сам запрет на запись (hosts.safe_write_hosts_file)
            log("Hosts: проверенные адреса записать не удалось — оставлены те, что уже в файле", "INFO")


def load_page_snapshot():
    """Снимок страницы Hosts: каталог, текст hosts и доступ. Только чтение."""
    from hosts.page_snapshot import load_page_snapshot as _load_page_snapshot

    return _load_page_snapshot()


def apply_hosts_changes(
    changes: dict[str, str | None],
    adobe: bool | None = None,
    *,
    clear: bool = False,
) -> HostsApplyResult:
    """Записывает то, что человек переключил на странице, и возвращает свежий снимок.

    changes — только переключённое: «сервис → профиль» или None («выключить»). Остальной выбор берётся здесь же,
    под замком записи: страница его не присылает, поэтому щелчок по одной плитке не может выключить другую.
    adobe — None, если блок Adobe не меняли. clear — «Выключить все»: прежний выбор забывается целиком.

    Сервис, у которого не ответил ни один адрес, не отменяет запись остальных: он остаётся каким был и попадает
    в ``refused`` вместе с причиной.

    Запись идёт сразу, с теми адресами, которые известны сейчас: нажатие тумблера
    не ждёт сеть. Проверку адресов только что включённых сервисов страница
    запускает следом (``recheck_applied``); найдёт лучший порядок — блок будет
    переписан ещё раз, уже без участия человека.
    """
    import time

    from log.log import log

    started_at = time.monotonic()
    manager = create_hosts_manager(
        status_callback=lambda message: log(f"Hosts: {message}", "DEBUG")
    )
    with _WRITE_LOCK:
        before = dict(getattr(load_page_snapshot(), "selection", None) or {})
        target = {} if clear else dict(before)
        for name, profile in (changes or {}).items():
            if _is_off(profile):
                target.pop(name, None)
            else:
                target[name] = str(profile).strip()
        switched_on = tuple(name for name, profile in target.items() if before.get(name) != profile)
        success, message, refused = _write_selection(manager, target, before, switched_on)
        if success and not save_user_selection(target):
            success, message = False, "Адреса записаны в hosts, но запомнить выбор не удалось: настройки программы не сохраняются."
        if success and adobe is not None:
            success = bool(manager.add_adobe_domains() if adobe else manager.remove_adobe_domains())
            message = str(manager.last_status or message)
        snapshot = None
        try:
            snapshot = load_page_snapshot()
        except Exception as exc:
            log(f"Hosts: не удалось перечитать состояние после записи: {exc}", "WARNING")
    if success and snapshot is not None and target and snapshot.readable and not snapshot.managed:
        # Запись прошла, а блока в файле уже нет: hosts тут же вернули назад.
        success = False
        message = (
            "Запись в hosts прошла, но другая программа тут же вернула файл к прежнему виду. Обычно это защита hosts "
            "в антивирусе: добавьте Zapret в исключения и попробуйте снова."
        )
    _report_switch(
        manager,
        before=before,
        target=target,
        asked=dict(changes or {}),
        adobe=adobe,
        refused=refused,
        success=success,
        message=message,
        shown=None if snapshot is None else snapshot.selection,
        seconds=time.monotonic() - started_at,
    )
    return HostsApplyResult(
        success=success,
        message=message,
        snapshot=snapshot,
        touched=tuple(name for name in switched_on if name not in refused) if success else (),
        refused=refused,
    )


def _nobody_answers(names) -> str:
    return (
        f"Не включено: {', '.join(_short(name) for name in names)}. Проверены все профили: из вашей сети сейчас не отвечает ни один "
        "сервер-посредник. Попробуйте поставить Zapret DNS на странице «Настройка DNS»."
    )


def _spare_words(replaced: dict[str, str], chosen: dict[str, str]) -> str:
    from hosts.page_plans import format_dns_profile_label

    said = [f"{_short(name)} пока работает через {format_dns_profile_label(profile) or profile}: "
            f"{format_dns_profile_label(chosen[name]) or chosen[name]} из вашей сети не отвечает" for name, profile in replaced.items()]
    return "; ".join(said) + ". Когда выбранный профиль ответит, программа вернёт его сама."


def _is_off(profile: object) -> bool:
    return not isinstance(profile, str) or profile.strip().lower() in _OFF_PROFILES


def _write_selection(manager, target: dict[str, str], before: dict[str, str], switched_on) -> tuple[bool, str, tuple[str, ...]]:
    """Пишет выбор ``target`` в hosts. Возвращает (записано ли, что сказать, кого включить не вышло).

    Сервисам, которых не удалось включить, в ``target`` возвращается прежнее значение: он и есть то, что записано.
    """
    from log.log import log
    from utils.probe_gate import Why

    success = bool(manager.apply_service_dns_selections(_acting(target), required=switched_on))
    stranded = [] if success else list(manager.stranded_services)
    if stranded:
        # Ни один посредник профиля не ответил: возможно, DNS-сервер профиля уже перевёл
        # сервис на другие. Свежие посредники спрашиваются у него самого, и запись — ещё раз.
        log(f"Hosts: посредники не отвечают ({', '.join(stranded)}) — спрашиваю свежие у DNS профиля", "INFO")
        try:
            check_addresses(target, why=Why.USER, recheck=set(stranded), silent=manager.silent_relays())
        except Exception as exc:
            log(f"Hosts: свежие посредники не получены: {exc}", "WARNING")
        else:
            success = bool(manager.apply_service_dns_selections(_acting(target), required=switched_on))
            stranded = [] if success else list(manager.stranded_services)
    spare_note = ""
    if stranded:
        # Выбранный профиль молчит и после свежих адресов: сервис включается через тот, что у этого человека работает.
        # Раньше человек перебирал профили сам и видел одно и то же «не отвечает» (26.12.2026).
        try:
            _find_working_profiles(recheck=set(stranded), force={name: target[name] for name in stranded if name in target})
        except Exception as exc:
            log(f"Hosts: работающий профиль не найден: {exc}", "WARNING")
        acting = _acting(target)
        replaced = {name: acting[name] for name in stranded if acting.get(name) != target.get(name)}
        if replaced:
            success = bool(manager.apply_service_dns_selections(acting, required=switched_on))
            stranded = [] if success else list(manager.stranded_services)
            if success:
                spare_note = _spare_words(replaced, target)
    message = spare_note or str(manager.last_status or "")
    if not stranded:
        return success, message, ()

    refused = tuple(stranded)
    for name in refused:
        if name in before:
            target[name] = before[name]
        else:
            target.pop(name, None)
    if target == before:
        return False, f"{_nobody_answers(refused)} Файл hosts не изменён.", refused
    rest = tuple(name for name in switched_on if name not in refused)
    success = bool(manager.apply_service_dns_selections(_acting(target), required=rest))
    if not success:
        return False, str(manager.last_status or message), refused
    return (
        True,
        f"{_nobody_answers(refused)} Остальное записано.",
        refused,
    )


# Сколько сервисов называть в строке журнала и сколько событий слать в автоотчёт: «DNS для всех» меняет их десятками.
_NAMED_SWITCHES = 6


def _report_switch(manager, *, before, target, asked, adobe, refused, success, message, shown, seconds) -> None:
    """Строка журнала и событие автоотчёта о каждом переключении человеком.

    Раньше щелчок в журнал не попадал вовсе, и жалобу «плитка отскочила» нельзя было проверить по отчётам.
    """
    from log.log import log
    from reports import features

    wanted = {name: None if _is_off(profile) else str(profile).strip() for name, profile in asked.items()}
    for name in before:
        if name not in wanted and name not in target:
            wanted[name] = None  # «Выключить все»
    moves = [f"{_short(name)}: {before.get(name) or 'выкл.'} → {profile or 'выкл.'}" for name, profile in wanted.items()]
    if adobe is not None:
        moves.insert(0, f"блокировка Adobe: {'вкл.' if adobe else 'выкл.'}")
    listed = "; ".join(moves[:_NAMED_SWITCHES]) or "без смены сервисов"
    if len(moves) > _NAMED_SWITCHES:
        listed += f"; ещё {len(moves) - _NAMED_SWITCHES}"
    outcome = ("записано частично" if refused else "записано") if success else f"НЕ записано: {message}"
    notes = []
    if refused:
        notes.append(f"не включено, нет рабочих адресов: {', '.join(_short(name) for name in refused)}")
    skipped = list(getattr(manager, "skipped_relays", ()) or ())
    if skipped:
        notes.append(f"молчащие посредники пропущены: {', '.join(skipped)}")
    tail = "".join(f" · {note}" for note in notes)
    log(f"Hosts, переключение: {listed} — {outcome}{tail} · {seconds:.1f} с", "INFO")  # причину неудачи уже сказал тот, у кого не вышло

    if success and shown is not None:
        # Плитка обязана показать ровно то, что записано. Расхождение — ошибка программы, её видно сразу.
        wrong = [name for name in wanted if name not in refused and shown.get(name) != wanted[name]]
        if wrong:
            log(f"Hosts, переключение: страница показывает не то, что записано: {', '.join(wrong[:_NAMED_SWITCHES])}", "ERROR")
            features.hosts_switch("mismatch", services=wrong[:_NAMED_SWITCHES], wanted=wanted)
    result = ("partial" if skipped else "ok") if success else "fail"
    done = [name for name in wanted if name not in refused]
    features.hosts_switch(result, services=done[:_NAMED_SWITCHES], wanted=wanted, reason="" if success else message, seconds=seconds)
    features.hosts_switch("refused", services=refused[:_NAMED_SWITCHES], wanted=wanted)


def recheck_applied(names) -> HostsCommandResult:
    """Сразу после записи: проверить адреса только что включённых сервисов.

    Если проверка нашла порядок лучше записанного (первый адрес молчит, есть живой) —
    блок в hosts переписывается. ``message`` — что сказать человеку (пусто — нечего),
    ``changed`` — переписан ли файл.
    """
    from utils.probe_gate import Why

    report = check_addresses(None, why=Why.USER, recheck=set(names or ()))
    changed = bool(report.changed) and bool(refresh_applied_selection().changed)
    note = describe_address_check(report) if changed or report.silent else ""
    return HostsCommandResult(success=True, message=note, changed=changed)


def load_hosts_text() -> HostsFileText:
    """Весь текст hosts для редактора. Только чтение: файл не создаётся."""
    from hosts.hosts import HOSTS_PATH, is_file_readonly, safe_read_hosts_file

    exists = HOSTS_PATH.exists()
    text = safe_read_hosts_file()
    return HostsFileText(
        text=text or "",
        path=str(HOSTS_PATH),
        exists=exists,
        readable=text is not None,
        read_only=bool(exists and is_file_readonly(HOSTS_PATH)),
    )


def save_hosts_text(text: str) -> HostsCommandResult:
    """Записывает весь текст hosts из редактора как есть.

    Защиту «только чтение» не снимает: это делает только кнопка
    «Восстановить права».
    """
    from hosts.hosts import HOSTS_PATH, is_file_readonly, safe_write_hosts_file

    if HOSTS_PATH.exists() and is_file_readonly(HOSTS_PATH):
        return HostsCommandResult(
            False,
            "Файл hosts защищён от записи (стоит «только чтение»). Снимите защиту в меню страницы Hosts.",
        )
    content = str(text or "")
    if content and not content.endswith("\n"):
        content += "\n"
    if not safe_write_hosts_file(content):
        return HostsCommandResult(False, "Не удалось записать файл hosts: нет прав или файл занят.")
    return HostsCommandResult(True, str(HOSTS_PATH), changed=True)


def names_on_address(address: str) -> list[str]:
    """Имена, которые блок ZapretGUI в hosts ведёт на этот адрес (для строки журнала оркестратора)."""
    from hosts.hosts import _iter_managed_hosts_block_rows, safe_read_hosts_file

    key = str(address or "").strip().strip("[]").casefold()
    if not key:
        return []
    rows = _iter_managed_hosts_block_rows((safe_read_hosts_file() or "").splitlines(keepends=True))
    return list(dict.fromkeys(str(domain) for domain, ip in rows if str(ip).strip().casefold() == key))


def _drop_dead_rows(address: str) -> bool:
    """Убирает из блока ZapretGUI строки с адресом, если он не отвечает и пробе, а интернет есть. True — убраны."""
    from hosts.address_probe import DEAD, check_address
    from hosts.relay_check import internet_reachable

    names = names_on_address(address)
    if not names or check_address(address, names[0]).verdict != DEAD or not internet_reachable():
        return False
    with _WRITE_LOCK:
        return create_hosts_manager().drop_address_rows(address)


def recheck_after_unreachable(address: str) -> bool:
    """Оркестратор увидел, что адрес из hosts не принимает соединение: это сигнал беды (utils.probe_gate,
    Why.SIGNAL) для сервисов, чьи строки ведут на него. Их адреса проверяются сразу, не дожидаясь плановой
    проверки раз в шесть часов, и блок hosts переписывается. True — проверка прошла."""
    from hosts.hosts import _build_service_selection_rows
    from log.log import log
    from reports import features
    from utils.probe_gate import Why, user_run_active

    if user_run_active():
        # идёт проверка по кнопке: её соединения не смешиваются с чужими
        return False
    key = str(address or "").strip().strip("[]").casefold()
    selection = load_user_selection()
    services = [
        name
        for name, profile in selection.items()
        if any(str(ip).strip().casefold() == key for _domain, ip in _build_service_selection_rows(_acting({name: profile}))[0])
    ]
    if not services:
        # в файле адрес есть, а по нынешнему выбору его быть не должно: строка осталась от прежнего выбора или адреса
        result = refresh_applied_selection()
        removed, reason = bool(result.changed), str(result.message or "")
        if not removed:
            # Сверка такую строку не трогает (выбор не сохранён: блок написала старая версия), и мёртвый адрес ломал сайт
            # часами (отчёты 25–26.12.2026: 32 часа у одного человека). Убирается только он и только после пробы.
            removed = _drop_dead_rows(key)
            reason = f"{reason}; {'адрес мёртв' if removed else 'проба мёртвым его не признала'}"
        log(f"Hosts: адрес {key} остался в файле от прежнего выбора: {'убран' if removed else 'не убран'} ({reason})", "INFO")
        features.hosts_stale_row(removed=removed, reason=reason)
        return False
    check_addresses(why=Why.SIGNAL, recheck=set(services), accused={key})
    refresh_applied_selection()
    return True


def load_user_selection() -> dict[str, str]:
    from hosts.proxy_domains import load_user_hosts_selection

    try:
        return dict(load_user_hosts_selection() or {})
    except Exception:
        hidden_error()
        return {}


def save_user_selection(selection: dict[str, str]) -> bool:
    from hosts.proxy_domains import save_user_hosts_selection

    try:
        return bool(save_user_hosts_selection(dict(selection)))
    except Exception:
        hidden_error()
        return False


def get_hosts_path_str() -> str:
    import os

    from utils.subproc import get_system32_path

    try:
        if os.name == "nt":
            sys_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR")
            if sys_root:
                return os.path.join(sys_root, "System32", "drivers", "etc", "hosts")
        return os.path.join(get_system32_path(), "drivers", "etc", "hosts")
    except Exception:
        hidden_error()
        return os.path.join(get_system32_path(), "drivers", "etc", "hosts")


def open_hosts_file() -> HostsCommandResult:
    import ctypes
    import os

    hosts_path = get_hosts_path_str()
    if not os.path.exists(hosts_path):
        return HostsCommandResult(False, f"Файл не найден: {hosts_path}")

    try:
        ctypes.windll.shell32.ShellExecuteW(None, "runas", "notepad.exe", hosts_path, None, 1)
        return HostsCommandResult(True, hosts_path)
    except Exception as exc:
        return HostsCommandResult(False, str(exc))
