"""Business facade for the shipped read-only Hosts SQLite catalog."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from config.runtime_layout import APPLICATION_PATHS, PACKAGED_RUNTIME
from hosts.catalog_overlay import apply_overlay, clean_overlay
from hosts.catalog_repository import (
    CATALOG_FILE_NAME,
    HOSTS_PROFILE_ID,
    HostsCatalog,
    empty_catalog,
    load_catalog,
)
from settings import store as settings_store


_SERVICE_MODE_DNS = "dns"
_SERVICE_MODE_HOSTS = "hosts"
_CACHE_LOCK = threading.RLock()
_CACHE: HostsCatalog | None = None
_CACHE_SIG: tuple[int, int] | None = None
_CACHE_PATH: Path | None = None
_CACHE_PROFILE_INDEX: dict[str, object] | None = None
_RECENT_SIG_PATH: Path | None = None
_RECENT_SIG: tuple[int, int] | None = None
_RECENT_SIG_CHECKED_AT = 0.0
_RECENT_SIG_TTL_SECONDS = 1.0
_MISSING_CATALOG_LOGGED = False
_LAST_LOAD_ERROR: tuple[Path, tuple[int, int] | None] | None = None
# Номер набора проверенных адресов (hosts.catalog_overlay): растёт при каждой его смене,
# чтобы кэш каталога и снимок страницы узнали, что адреса стали другими.
_OVERLAY_REVISION = 0

# Explicit test seam.  Production always receives the installation root.
MAIN_DIRECTORY = str(APPLICATION_PATHS.root)


def _log(message: str, level: str = "INFO") -> None:
    try:
        from log.log import log as log_impl  # type: ignore

        log_impl(message, level)
    except Exception:
        print(f"[{level}] {message}")


def _clean_str(value: object) -> str:
    return str(value or "").strip()


def _get_hosts_catalog_path() -> Path:
    if PACKAGED_RUNTIME:
        return Path(MAIN_DIRECTORY) / "system" / CATALOG_FILE_NAME
    project_root = Path(__file__).resolve().parents[3]
    return project_root / "private_zapretgui" / "resources" / "system" / CATALOG_FILE_NAME


def get_hosts_catalog_path() -> Path:
    return _get_hosts_catalog_path()


def _remember_recent_signature(path: Path, signature: tuple[int, int]) -> None:
    global _RECENT_SIG_PATH, _RECENT_SIG, _RECENT_SIG_CHECKED_AT
    _RECENT_SIG_PATH = path
    _RECENT_SIG = signature
    _RECENT_SIG_CHECKED_AT = time.monotonic()


def _recent_signature(path: Path) -> tuple[int, int] | None:
    if _RECENT_SIG_PATH != path or _RECENT_SIG is None:
        return None
    if time.monotonic() - _RECENT_SIG_CHECKED_AT > _RECENT_SIG_TTL_SECONDS:
        return None
    return _RECENT_SIG


def _path_signature(path: Path) -> tuple[int, int] | None:
    # Дата изменения и размер: без чтения и хэширования всего файла.
    # Содержимое проверяется при настоящей загрузке (load_catalog).
    try:
        stat = path.stat()
    except OSError:
        return None
    signature = (int(stat.st_mtime_ns), int(stat.st_size))
    _remember_recent_signature(path, signature)
    return signature


def _load_catalog() -> HostsCatalog:
    global _CACHE, _CACHE_SIG, _CACHE_PATH, _CACHE_PROFILE_INDEX
    global _MISSING_CATALOG_LOGGED, _LAST_LOAD_ERROR

    path = _get_hosts_catalog_path()
    with _CACHE_LOCK:
        signature = _recent_signature(path)
        if signature is None and path.is_file():
            signature = _path_signature(path)

        if (
            _CACHE is not None
            and _CACHE_PATH == path
            and _CACHE_SIG == signature
        ):
            return _CACHE

        if not path.is_file():
            if not _MISSING_CATALOG_LOGGED:
                _log(f"База hosts-каталога не найдена: {path}", "WARNING")
                _MISSING_CATALOG_LOGGED = True
            _CACHE = empty_catalog()
            _CACHE_PATH = path
            _CACHE_SIG = None
            _CACHE_PROFILE_INDEX = None
            return _CACHE

        _MISSING_CATALOG_LOGGED = False
        try:
            catalog = load_catalog(path)
        except Exception as exc:
            error_key = (path, signature)
            if _LAST_LOAD_ERROR != error_key:
                _log(f"База hosts-каталога отклонена: {exc}", "ERROR")
                _LAST_LOAD_ERROR = error_key
            catalog = empty_catalog()
        else:
            _LAST_LOAD_ERROR = None
            # Поверх снимка каталога — адреса, проверенные на этом компьютере.
            catalog = apply_overlay(catalog, _read_engine_overlay())

        _CACHE = catalog
        _CACHE_PATH = path
        _CACHE_SIG = signature
        _CACHE_PROFILE_INDEX = None
        return catalog


def _read_engine_overlay() -> dict:
    try:
        return clean_overlay(settings_store.get_hosts_engine())
    except Exception as exc:
        _log(f"Не удалось прочитать проверенные адреса hosts из настроек: {exc}", "WARNING")
        return {}


def get_engine_overlay() -> dict:
    """Набор адресов, проверенных на этом компьютере (в строгом виде, см. hosts.catalog_overlay)."""
    return _read_engine_overlay()


def set_engine_overlay(overlay: dict) -> bool:
    """Запоминает набор проверенных адресов. Если адреса стали другими — сбрасывает кэш каталога,
    и дальше вся программа видит новые; одна лишь отметка времени проверки кэш не трогает."""
    global _OVERLAY_REVISION
    cleaned = clean_overlay(overlay)
    changed = cleaned["services"] != _read_engine_overlay().get("services") or cleaned["catalog"] != _read_engine_overlay().get("catalog")
    try:
        settings_store.set_hosts_engine(cleaned)
    except Exception as exc:
        _log(f"Не удалось сохранить проверенные адреса hosts: {exc}", "WARNING")
        return False
    if changed:
        with _CACHE_LOCK:
            _OVERLAY_REVISION += 1
        invalidate_hosts_catalog_cache()
    return True


def load_shipped_catalog() -> HostsCatalog:
    """Каталог как он поставлен, без проверенных адресов: с ним движок сверяет и из него берёт запас."""
    try:
        return load_catalog(_get_hosts_catalog_path())
    except Exception:
        return empty_catalog()


def invalidate_hosts_catalog_cache() -> None:
    global _CACHE, _CACHE_SIG, _CACHE_PATH, _CACHE_PROFILE_INDEX
    global _RECENT_SIG_PATH, _RECENT_SIG, _RECENT_SIG_CHECKED_AT
    with _CACHE_LOCK:
        _CACHE = None
        _CACHE_SIG = None
        _CACHE_PATH = None
        _CACHE_PROFILE_INDEX = None
        _RECENT_SIG_PATH = None
        _RECENT_SIG = None
        _RECENT_SIG_CHECKED_AT = 0.0


def get_hosts_catalog_signature() -> tuple[str, int, int] | None:
    """Return (path, mtime_ns, file size) outside the GUI thread."""
    path = _get_hosts_catalog_path()
    if not path.is_file():
        return None
    with _CACHE_LOCK:
        signature = _recent_signature(path)
        if signature is None:
            signature = _path_signature(path)
    if signature is None:
        return None
    revision, size = signature
    # Набор проверенных адресов меняет строки сервисов так же, как новый файл каталога.
    return str(path), revision + _OVERLAY_REVISION, size


def get_dns_profiles() -> list[str]:
    return list(_load_catalog().dns_profiles)


def get_dns_profile_display_name(profile_id: str) -> str:
    profile_id = _clean_str(profile_id)
    if not profile_id:
        return ""
    return _load_catalog().dns_profile_names.get(profile_id, profile_id)


def get_all_services() -> list[str]:
    return list(_load_catalog().service_order)


def get_service_domains(service_name: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for domain, ips in _load_catalog().service_entries.get(service_name, []) or []:
        domain_key = _clean_str(domain).casefold()
        if not domain_key or domain_key in result:
            continue
        for ip_address in ips or []:
            value = _clean_str(ip_address)
            if value:
                result[domain_key] = value
                break
    return result


def _profile_is_offered(catalog: HostsCatalog, service_name: str, profile_id: str) -> bool:
    """Предлагает ли профиль этот сервис: в поставленном каталоге у профиля есть адрес для каждого имени.

    Проверенные на компьютере адреса сюда не входят. Раньше имя, убранное из-за мёртвого посредника, делало
    профиль «неполным»: он пропадал с плитки, а сохранённый выбор молча переезжал на другой профиль
    (84 случая из 134 на каталоге 2026.12.24.1).
    """
    if profile_id not in catalog.dns_profiles:
        return False
    profile_index = catalog.dns_profiles.index(profile_id)
    required: set[str] = set()
    covered: set[str] = set()
    for domain, ips in catalog.offered_entries(service_name):
        if not domain:
            continue
        required.add(domain.casefold())
        if ips and profile_index < len(ips) and ips[profile_index]:
            covered.add(domain.casefold())
    return bool(required) and covered == required


def _get_profile_rows(
    catalog: HostsCatalog,
    service_name: str,
    profile_id: str,
) -> list[tuple[str, str]]:
    """Строки (имя, адрес), которые профиль пишет для сервиса сейчас: без имён, оставшихся без живого адреса."""
    if not _profile_is_offered(catalog, service_name, profile_id):
        return []
    profile_index = catalog.dns_profiles.index(profile_id)
    return [
        (domain, ips[profile_index])
        for domain, ips in catalog.service_entries.get(service_name, []) or []
        if ips and profile_index < len(ips) and ips[profile_index]
    ]


def get_service_domain_ip_rows(service_name: str, profile_name: str) -> list[tuple[str, str]]:
    return _get_profile_rows(
        _load_catalog(),
        service_name,
        _clean_str(profile_name),
    )


def without_any_relay(selection: dict[str, str]) -> set[str]:
    """Сервисы выбора «сервис → профиль», чьи имена поставленный каталог ведёт через посредника, а после проверки адресов
    не осталось ни одного такого имени. Для всего выбора сразу: список посредников стоит 45 мс, а сервисов бывает 88."""
    shipped = load_shipped_catalog()
    relays = relay_addresses_of(shipped)
    lost: set[str] = set()
    for service_name, profile_name in selection.items():
        profile = _clean_str(profile_name)
        led = {domain.casefold() for domain, ip in _get_profile_rows(shipped, service_name, profile) if _clean_str(ip).casefold() in relays}
        if led and led.isdisjoint(domain.casefold() for domain, _ip in get_service_domain_ip_rows(service_name, profile)):
            lost.add(service_name)
    return lost


def _get_service_available_dns_profiles_from_catalog(
    catalog: HostsCatalog,
    service_name: str,
) -> list[str]:
    return [
        profile_id
        for profile_id in catalog.dns_profiles
        if _profile_is_offered(catalog, service_name, profile_id)
    ]


def get_service_available_dns_profiles(service_name: str) -> list[str]:
    return _get_service_available_dns_profiles_from_catalog(_load_catalog(), service_name)


# Через столько сервисов должен вести один адрес профиля, чтобы считаться посредником.
RELAY_MIN_SERVICES = 5


def get_relay_addresses() -> set[str]:
    """Адреса серверов-посредников из каталога.

    Посредник — адрес, через который один профиль ведёт имена сразу многих
    сервисов. Настоящий адрес сайта, даже общий для десятка имён, принадлежит
    одному сервису (в каталоге 2026.10.09.6 посредники ведут от 5 до 92
    сервисов, остальные адреса — не больше трёх).
    """
    return relay_addresses_of(_load_catalog())


def relay_addresses_of(catalog: HostsCatalog) -> set[str]:
    """То же для любого каталога: умный движок считает посредников по поставленному каталогу."""
    services_by_address: dict[tuple[int, str], set[str]] = {}
    for service_name, entries in catalog.service_entries.items():
        if catalog.service_modes.get(_clean_str(service_name).casefold()) != _SERVICE_MODE_DNS:
            continue
        for _domain, ips in entries or []:
            for profile_index, ip_address in enumerate(ips or []):
                value = _clean_str(ip_address).casefold()
                if value:
                    services_by_address.setdefault((profile_index, value), set()).add(service_name)
    return {
        address
        for (_profile_index, address), services in services_by_address.items()
        if len(services) >= RELAY_MIN_SERVICES
    }


def direct_service_with_ipv4(hostname: str) -> str:
    """Название сервиса, тумблер которого записывает этому имени адрес IPv4. Пусто — такого нет.

    Нужен «Проверке домена»: когда Windows ведёт программы на адрес IPv6, по которому сайт не
    открывается, тумблер этого сервиса возвращает имя на IPv4.
    """
    wanted = _clean_str(hostname).rstrip(".").casefold()
    if not wanted:
        return ""
    catalog = load_shipped_catalog()
    index = _infer_direct_profile_index(catalog)
    if index is None:
        return ""
    for service_name in catalog.service_order:
        if catalog.service_modes.get(_clean_str(service_name).casefold()) == _SERVICE_MODE_DNS:
            continue
        for domain, ips in catalog.service_entries.get(service_name, []):
            address = _clean_str(ips[index]) if index < len(ips) else ""
            if address and ":" not in address and _clean_str(domain).casefold() == wanted:
                return service_name
    return ""


def _infer_direct_profile_index(catalog: HostsCatalog) -> int | None:
    try:
        return catalog.dns_profiles.index(HOSTS_PROFILE_ID)
    except ValueError:
        return None


def service_has_proxy_profiles(service_name: str) -> bool:
    mode = _load_catalog().service_modes.get(_clean_str(service_name).casefold())
    return mode == _SERVICE_MODE_DNS


def _build_services_profile_index(catalog: HostsCatalog) -> dict[str, object]:
    services = list(catalog.service_order)
    profiles = list(catalog.dns_profiles)
    available_by_service: dict[str, list[str]] = {}
    profile_domain_ip_candidates_by_service: dict[str, dict[str, dict[str, list[str]]]] = {}
    domain_names_by_service: dict[str, list[str]] = {}
    direct_index = _infer_direct_profile_index(catalog)
    direct_profile = profiles[direct_index] if direct_index is not None else None

    for service_name in services:
        domain_names: list[str] = []
        seen_domains: set[str] = set()
        for domain, _ips in catalog.offered_entries(service_name):
            domain_key = _clean_str(domain).casefold()
            if domain_key and domain_key not in seen_domains:
                seen_domains.add(domain_key)
                domain_names.append(domain)
        domain_names_by_service[service_name] = domain_names

        available = _get_service_available_dns_profiles_from_catalog(catalog, service_name)
        service_candidates: dict[str, dict[str, list[str]]] = {}
        for profile_id in available:
            candidates: dict[str, list[str]] = {}
            for domain, ip_address in _get_profile_rows(catalog, service_name, profile_id):
                ip_value = _clean_str(ip_address)
                values = candidates.setdefault(_clean_str(domain).casefold(), [])
                if ip_value and ip_value not in values:
                    values.append(ip_value)
            service_candidates[profile_id] = candidates
        available_by_service[service_name] = available
        profile_domain_ip_candidates_by_service[service_name] = service_candidates

    return {
        "dns_profiles": profiles,
        "dns_profile_names": dict(catalog.dns_profile_names),
        "services": services,
        "available_by_service": available_by_service,
        "has_proxy_by_service": {
            service_name: catalog.service_modes.get(service_name.casefold()) == _SERVICE_MODE_DNS
            for service_name in services
        },
        "category_by_service": dict(catalog.service_categories),
        "icon_by_service": dict(catalog.service_icons),
        "service_id_by_name": dict(catalog.service_id_by_name),
        "direct_profile": direct_profile,
        "domain_names_by_service": domain_names_by_service,
        "profile_domain_ip_candidates_by_service": profile_domain_ip_candidates_by_service,
    }


def get_services_profile_index() -> dict[str, object]:
    global _CACHE_PROFILE_INDEX
    with _CACHE_LOCK:
        if _CACHE_PROFILE_INDEX is not None:
            return _CACHE_PROFILE_INDEX
    catalog = _load_catalog()
    with _CACHE_LOCK:
        if _CACHE_PROFILE_INDEX is None:
            _CACHE_PROFILE_INDEX = _build_services_profile_index(catalog)
        return _CACHE_PROFILE_INDEX


def get_service_domain_ip_map(service_name: str, profile_name: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for domain, ip_address in get_service_domain_ip_rows(service_name, profile_name):
        domain_key = _clean_str(domain).casefold()
        if domain_key and domain_key not in result:
            result[domain_key] = ip_address
    return result


# замена пропавшего профиля пишется в журнал один раз за запуск: выбор читается при каждой проверке hosts,
# и одна и та же строка про WorkOS повторялась в журнале владельца по пять раз (2026-12-18)
_SWITCH_LOGGED: set[tuple[str, str]] = set()


def load_user_hosts_selection() -> dict[str, str]:
    """Translate durable service IDs from settings.sqlite3 to current names."""
    try:
        stored = dict(settings_store.get_hosts_selection() or {})
        catalog = _load_catalog()
    except Exception as exc:
        _log(f"Не удалось прочитать выбор hosts из settings.sqlite3: {exc}", "WARNING")
        return {}

    names_casefold = {name.casefold(): name for name in catalog.service_id_by_name}
    result: dict[str, str] = {}
    for key, profile_id in stored.items():
        key_text = _clean_str(key)
        service_name = catalog.service_name_by_id.get(key_text)
        if service_name is None:
            service_name = names_casefold.get(key_text.casefold())
        if service_name is None:
            continue
        available = _get_service_available_dns_profiles_from_catalog(catalog, service_name)
        if profile_id in available:
            result[service_name] = profile_id
        elif available:
            # Профиль убрали из каталога (посредник умер или перестал открывать сервис):
            # сервис не выключается молча, а переходит на первый доступный профиль.
            # Блок hosts переписывается при запуске (refresh_applied_selection).
            result[service_name] = available[0]
            if (service_name, str(profile_id)) in _SWITCH_LOGGED:
                continue
            _SWITCH_LOGGED.add((service_name, str(profile_id)))
            _log(
                f"Hosts: у «{service_name}» больше нет профиля {profile_id}, выбран {available[0]}",
                "INFO",
            )
    return result


def has_saved_user_hosts_selection() -> bool:
    """Есть ли в settings.sqlite3 хоть какой-то выбор hosts, включая уже недоступные профили."""
    try:
        return bool(settings_store.get_hosts_selection())
    except Exception as exc:
        _log(f"Не удалось прочитать выбор hosts из settings.sqlite3: {exc}", "WARNING")
        return False


def save_user_hosts_selection(selected_profiles: dict[str, str]) -> bool:
    """Store stable service IDs and retain choices for temporarily removed services."""
    try:
        catalog = _load_catalog()
        previous = dict(settings_store.get_hosts_selection() or {})
        known_ids = set(catalog.service_name_by_id)
        known_names = {name.casefold() for name in catalog.service_id_by_name}
        durable = {
            _clean_str(key): _clean_str(value)
            for key, value in previous.items()
            if _clean_str(key) not in known_ids
            and _clean_str(key).casefold() not in known_names
            and _clean_str(key)
            and _clean_str(value)
        }
        names_casefold = {name.casefold(): name for name in catalog.service_id_by_name}
        for raw_name, raw_profile in dict(selected_profiles or {}).items():
            service_name = names_casefold.get(_clean_str(raw_name).casefold())
            profile_id = _clean_str(raw_profile)
            if service_name is None:
                continue
            if profile_id not in _get_service_available_dns_profiles_from_catalog(catalog, service_name):
                continue
            durable[catalog.service_id_by_name[service_name]] = profile_id
        return bool(settings_store.set_hosts_selection(durable))
    except Exception as exc:
        _log(f"Не удалось сохранить выбор hosts в settings.sqlite3: {exc}", "WARNING")
        return False


__all__ = [
    "has_saved_user_hosts_selection",
    "get_all_services",
    "get_dns_profile_display_name",
    "get_dns_profiles",
    "get_engine_overlay",
    "get_hosts_catalog_path",
    "get_hosts_catalog_signature",
    "get_service_available_dns_profiles",
    "get_service_domain_ip_map",
    "get_service_domain_ip_rows",
    "get_service_domains",
    "get_services_profile_index",
    "invalidate_hosts_catalog_cache",
    "load_user_hosts_selection",
    "load_shipped_catalog",
    "relay_addresses_of",
    "save_user_hosts_selection",
    "set_engine_overlay",
    "service_has_proxy_profiles",
]
