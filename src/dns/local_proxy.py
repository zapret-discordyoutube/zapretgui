"""Шифрованный DNS через встроенный dnscrypt-proxy: запуск, остановка, починка.

Windows сама не умеет DNSCrypt и ODoH, поэтому при выборе такого режима
программа ставит на компьютер службу Windows «ZapretDnsCrypt» с движком
dnscrypt-proxy. Движок слушает обычные DNS-запросы на 127.0.0.1 (и ::1) и
шифрует их по дороге, а в сетевой адаптер прописывается адрес 127.0.0.1.

Почему служба, а не процесс программы: DNS должен работать и после закрытия
окна, и после перезагрузки. Упал движок — Windows сама поднимает его снова.

Порядок запуска (start) защищает интернет пользователя: адаптеры получают
127.0.0.1 только после того, как движок реально ответил на DNS-запрос. Не
ответил — служба убирается (или возвращается прежний режим), адаптеры не
тронуты, причина уходит на страницу.

Движок копируется из установки (exe\\dnscrypt-proxy.exe) в свою папку
user\\dnscrypt. Обновление программы заменяет файлы в exe\\ и снимает все её
процессы; копию оно не трогает, и Windows тут же перезапускает службу —
интернет не пропадает на время установки. Новую версию движка копия
получает при следующем запуске программы (repair).

Режим нигде отдельно не хранится: он записан в первой строке файла настроек
движка (dns.local_proxy_config), поэтому страница показывает то, что
запущено на самом деле.
"""

from __future__ import annotations

import re
import time
import hashlib
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from dns import local_proxy_catalog as catalog
from dns.local_proxy_config import LISTEN_IPV4, LISTEN_IPV6, build_config, read_mode, read_server, read_upstreams
from dns.step_log import timed_step
from log.log import log

SERVICE_NAME = "ZapretDnsCrypt"
SERVICE_DISPLAY_NAME = "Zapret: шифрованный DNS (dnscrypt-proxy)"
SERVICE_DESCRIPTION = (
    "Шифрует DNS-запросы этого компьютера (DNSCrypt, ODoH). Ставится и убирается в ZapretGUI: «Настройка DNS»."
)
EXE_NAME = "dnscrypt-proxy.exe"
CONFIG_NAME = "dnscrypt-proxy.toml"
LOG_NAME = "dnscrypt-proxy.log"
LOCAL_ADDRESSES = frozenset({LISTEN_IPV4, LISTEN_IPV6})
# Движок сначала опрашивает серверы; на медленной линии это занимает несколько секунд.
START_TIMEOUT_S = 25.0
_POLL_S = 0.5


@dataclass(frozen=True, slots=True)
class LocalProxyResult:
    success: bool
    message: str = ""
    # Слушает ли движок ещё и ::1 — тогда его можно прописать адаптеру как IPv6 DNS.
    listen_ipv6: bool = False
    # Движок работает, но ни один сервер режима ему не ответил: дело в сервере или в линии, а не в программе.
    no_server: bool = False


def available(system=None) -> bool:
    """Whether this system can run the built-in encrypted DNS (a test-supplied ``system`` always can)."""
    if system is not None:
        return True
    from platforms import Cap, current

    return current().has(Cap.LOCAL_DNS_PROXY)


NOT_AVAILABLE_TEXT = "Встроенный шифрованный DNS есть только в Windows: здесь серверы ставятся обычными адресами."


def _system(system):
    if system is not None:
        return system
    from dns import local_proxy_windows

    return local_proxy_windows


def _config_path(system) -> Path:
    return system.work_dir() / CONFIG_NAME


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _same_file(first: Path, second: Path) -> bool:
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
        return hashlib.sha256(first.read_bytes()).digest() == hashlib.sha256(second.read_bytes()).digest()
    except OSError:
        return False


def _command(exe: Path, config: Path) -> str:
    return f'"{exe}" -config "{config}"'


# Что движок пишет о сервере, который не взял → слова для человека. Полный текст ошибки остаётся в его журнале.
_REASONS = (
    ("lying resolver", "сервер отвечает не так, как ждёт шифрованный DNS"),
    ("certificate", "сервер показал чужой сертификат"),
    ("timeout", "сервер молчит"),
    ("deadline exceeded", "сервер молчит"),
    ("forcibly closed", "соединение с сервером обрывают"),
    ("reset by peer", "соединение с сервером обрывают"),
    ("EOF", "соединение с сервером обрывают"),
    ("actively refused", "сервер не принимает соединение"),
    ("unreachable", "до сервера нет дороги"),
    ("522", "сервер выключен или до него не дойти"),
)


def _no_server_reason(system, log_from: int) -> str:
    """Почему серверы не подошли, одной фразой. Раньше человек видел три сырые строки журнала движка: длинный адрес запроса
    занимал всё место, и сама причина обрезалась (автоотчёты 26.12.2026, 23 человека)."""
    text = _read(system.work_dir() / LOG_NAME)
    lines = text[log_from if len(text) >= log_from else 0:].splitlines()
    found = [line for line in lines if "[ERROR]" in line or "[CRITICAL]" in line or "[WARNING]" in line or "lying resolver" in line]
    for line in found:
        for mark, words in _REASONS:
            if mark.casefold() in line.casefold():
                return words
    # незнакомая ошибка: без времени и без вопроса в адресе («?dns=…»), начало которого у всех одно
    return re.sub(r"^\[[^\]]*\]\s*", "", re.sub(r"\?dns=\S*", "", found[-1])).strip()[:160] if found else ""


def active_mode(system=None) -> str:
    """Режим работающего шифрованного DNS или пустая строка.

    Режим есть, только когда есть и служба, и её файл настроек: без службы
    на 127.0.0.1 никто не отвечает, что бы ни было записано в файле.
    """
    if not available(system):
        return ""
    system = _system(system)
    if not system.service_state(SERVICE_NAME):
        return ""
    return read_mode(_read(_config_path(system)))


def is_ours(system=None) -> bool:
    """Ставила ли движок эта программа. На 127.0.0.1 бывает и DNS самого человека (AdGuard Home, Acrylic): его не трогаем."""
    return available(system) and bool(read_mode(_read(_config_path(_system(system)))))


def active_server(system=None) -> str:
    """Название плитки, чей сервер работает в режиме DoH; у остальных режимов и без службы — пусто."""
    if not available(system):
        return ""
    system = _system(system)
    if not system.service_state(SERVICE_NAME):
        return ""
    return read_server(_read(_config_path(system)))


def uses_local_proxy(addresses: Iterable[str]) -> bool:
    """Есть ли среди адресов DNS адаптеров адрес встроенного движка."""
    return any(str(item or "").strip() in LOCAL_ADDRESSES for item in addresses)


# Так движок пишет, что ни один сервер режима не годится (не отвечает или
# подменяет ответы — «lying resolver»). Дальше он сам ничего не дождётся:
# замер на win10 2026-11-01 — у GeoHide это видно через 4 с, а программа
# ждала все START_TIMEOUT_S и только потом ставила DNS без шифрования.
NO_SERVERS_MARK = "waiting for at least one server to be reachable"


def _wait_answer(system, log_from: int = 0) -> bool:
    """Ждёт первого ответа движка; False — не дождались или движок сам сказал, что серверов нет.

    log_from — сколько символов журнала было до запуска: старые строки прошлых запусков не в счёт.

    Время считается и по паузам, и по часам: проверка ответа (``system.answers``) сама идёт до
    1,5 с, пока движок молчит, и одни паузы по 0,5 с растягивали ожидание в четыре раза
    (замер у человека 2026-11-17: «ожидание первого ответа — 98728 мс» вместо 25 с).
    """
    log_path = system.work_dir() / LOG_NAME
    started = time.monotonic()
    waited = 0.0
    while max(waited, time.monotonic() - started) < START_TIMEOUT_S:
        if system.answers(LISTEN_IPV4):
            return True
        text = _read(log_path)
        # Движок начал журнал заново и он короче прежнего: старого хвоста уже нет, читаем с начала.
        if NO_SERVERS_MARK in text[log_from if len(text) >= log_from else 0:]:
            log(f"DNS: шифрованный DNS сообщил, что ни один сервер не годится (через {max(waited, time.monotonic() - started):.1f} с)", "INFO")
            return False
        system.sleep(_POLL_S)
        waited += _POLL_S
    return False


def _remove_service(system) -> None:
    if system.service_state(SERVICE_NAME):
        system.stop_service(SERVICE_NAME)
        system.delete_service(SERVICE_NAME)


def _ensure_service(system, exe: Path, config: Path) -> tuple[bool, str]:
    """Служба с нужной командой запуска; чужая или устаревшая запись пересоздаётся."""
    command = _command(exe, config)
    if system.service_state(SERVICE_NAME):
        if system.service_image_path(SERVICE_NAME).strip().casefold() == command.casefold():
            return True, ""
        system.stop_service(SERVICE_NAME)
        system.delete_service(SERVICE_NAME)
    return system.create_service(
        SERVICE_NAME,
        command,
        display_name=SERVICE_DISPLAY_NAME,
        description=SERVICE_DESCRIPTION,
    )


def _roll_back(system, exe: Path, config: Path, previous_config: str) -> None:
    """Запуск не удался: вернуть прежний режим, а если его не было — убрать службу."""
    if not previous_config:
        _remove_service(system)
        try:
            config.unlink(missing_ok=True)
        except OSError:
            pass
        return
    try:
        config.write_text(previous_config, encoding="utf-8")
    except OSError as exc:
        log(f"DNS: не удалось вернуть прежние настройки шифрованного DNS: {exc}", "WARNING")
        return
    ok, _error = _ensure_service(system, exe, config)
    if ok:
        system.start_service(SERVICE_NAME)


def _busy_port_text(system) -> str:
    try:
        holder = str(system.port_53_holder() or "")
    except Exception as exc:
        log(f"DNS: не удалось узнать, кто держит порт 53: {exc}", "INFO")
        holder = ""
    if holder:
        return f"Порт 53 на этом компьютере занят: {holder}. Закройте эту программу и выберите шифрованный DNS снова."
    return (
        "Порт 53 на этом компьютере занят другой программой. Обычно это служба Windows "
        "«Общий доступ к подключению к Интернету» (раздача интернета, Hyper-V, WSL) "
        "или другой DNS-посредник. Закройте её и выберите шифрованный DNS снова."
    )


def start(
    mode: str,
    *,
    upstreams: tuple[catalog.Upstream, ...] = (),
    server_name: str = "",
    system=None,
) -> LocalProxyResult:
    """Запускает шифрованный DNS в режиме mode и ждёт, пока он ответит на запрос.

    Режиму DoH нужны серверы плитки (upstreams) и её название (server_name).
    """
    if not available(system):
        return LocalProxyResult(False, NOT_AVAILABLE_TEXT)
    system = _system(system)
    if mode not in catalog.MODES:
        return LocalProxyResult(False, f"Неизвестный режим шифрованного DNS: {mode}")
    if mode == catalog.MODE_DOH and not upstreams:
        return LocalProxyResult(False, "У сервера нет шифрованного адреса (DoH) или адреса IPv4: через посредника его не поставить.")
    shipped = system.shipped_exe()
    if not shipped.is_file():
        return LocalProxyResult(
            False,
            "В установке нет файла exe\\dnscrypt-proxy.exe. Переустановите программу или обновите её.",
        )
    work = system.work_dir()
    exe, config = work / EXE_NAME, work / CONFIG_NAME
    previous_config = _read(config) if system.service_state(SERVICE_NAME) else ""

    # Свою службу останавливаем до проверки порта: иначе порт занят ею самой.
    if system.service_state(SERVICE_NAME):
        with timed_step("шифрованный DNS: остановка прежней службы"):
            system.stop_service(SERVICE_NAME)
    listen_ipv6 = bool(system.ipv6_loopback_available())
    with timed_step("шифрованный DNS: проверка порта 53"):
        port_free = system.port_53_free(ipv6=listen_ipv6)
    if not port_free:
        _roll_back(system, exe, config, previous_config)
        return LocalProxyResult(False, _busy_port_text(system))

    try:
        work.mkdir(parents=True, exist_ok=True)
        if not _same_file(shipped, exe):
            shutil.copy2(shipped, exe)
        config.write_text(
            build_config(
                mode,
                log_path=str(work / LOG_NAME),
                listen_ipv6=listen_ipv6,
                upstreams=tuple(upstreams),
                server_name=server_name,
            ),
            encoding="utf-8",
        )
        with timed_step("шифрованный DNS: права службы на папку"):
            system.grant_service_access(work)
    except OSError as exc:
        _roll_back(system, exe, config, previous_config)
        return LocalProxyResult(False, f"Не удалось подготовить папку шифрованного DNS: {exc}")

    with timed_step("шифрованный DNS: проверка настроек движком"):
        ok, output = system.check_config(exe, config)
    if not ok:
        _roll_back(system, exe, config, previous_config)
        return LocalProxyResult(False, f"dnscrypt-proxy не принял настройки: {output[-300:]}")

    with timed_step("шифрованный DNS: запись службы Windows"):
        ok, error = _ensure_service(system, exe, config)
    if not ok:
        _roll_back(system, exe, config, previous_config)
        return LocalProxyResult(False, f"Не удалось создать службу Windows {SERVICE_NAME}: {error}")
    log_from = len(_read(work / LOG_NAME))
    with timed_step("шифрованный DNS: запуск службы"):
        started, reason = system.start_service(SERVICE_NAME)
    if not started:
        _roll_back(system, exe, config, previous_config)
        return LocalProxyResult(False, f"Служба Windows {SERVICE_NAME} не запустилась: {reason}")
    with timed_step("шифрованный DNS: ожидание первого ответа"):
        answered = _wait_answer(system, log_from)
    if not answered:
        why = _no_server_reason(system, log_from)
        _roll_back(system, exe, config, previous_config)
        return LocalProxyResult(
            False,
            "Шифрованный DNS не ответил" + (f" ({why})" if why else "") + ": серверы этого режима недоступны на вашей линии. "
            "DNS на адаптерах не менялся.",
            no_server=True,
        )
    log(f"DNS: шифрованный DNS запущен, режим {mode}", "INFO")
    return LocalProxyResult(True, listen_ipv6=listen_ipv6)


def stop(*, system=None) -> None:
    """Убирает службу шифрованного DNS и её файл настроек."""
    if not available(system):
        return
    system = _system(system)
    had_service = bool(system.service_state(SERVICE_NAME))
    _remove_service(system)
    try:
        _config_path(system).unlink(missing_ok=True)
    except OSError:
        pass
    if had_service:
        log("DNS: шифрованный DNS остановлен", "INFO")


def stop_if_unused(adapter_addresses: Iterable[str], *, system=None) -> bool:
    """Останавливает движок, если ни один адаптер больше не смотрит на 127.0.0.1."""
    if not available(system):
        return False
    system = _system(system)
    if uses_local_proxy(adapter_addresses) or not system.service_state(SERVICE_NAME):
        return False
    stop(system=system)
    return True


def repair(adapter_addresses: Iterable[str], *, system=None) -> str:
    """Проверка при запуске программы: что сделано — строкой для журнала, иначе пусто.

    - адаптеры смотрят на 127.0.0.1, режим известен, а служба не работает
      или движок в ней старый — служба поднимается заново;
    - служба есть, а ни один адаптер ею не пользуется — она убирается.
    """
    if not available(system):
        return ""
    system = _system(system)
    state = system.service_state(SERVICE_NAME)
    work = system.work_dir()
    exe, config = work / EXE_NAME, work / CONFIG_NAME
    config_text = _read(config)
    mode = read_mode(config_text)
    if not uses_local_proxy(adapter_addresses):
        if state:
            stop(system=system)
            return "шифрованный DNS не используется ни одним адаптером — служба убрана"
        return ""
    if not mode:
        return ""
    shipped = system.shipped_exe()
    outdated = shipped.is_file() and not _same_file(shipped, exe)
    wrong_command = bool(state) and system.service_image_path(SERVICE_NAME).strip().casefold() != _command(
        exe, config
    ).casefold()
    if state == "running" and not outdated and not wrong_command:
        return ""
    # Режим DoH поднимается с теми же серверами, что записаны в файле настроек.
    result = start(mode, upstreams=read_upstreams(config_text), server_name=read_server(config_text), system=system)
    if result.success:
        return f"шифрованный DNS ({mode}) поднят заново"
    return f"шифрованный DNS ({mode}) не удалось поднять: {result.message}"


__all__ = [
    "LOCAL_ADDRESSES",
    "LocalProxyResult",
    "SERVICE_NAME",
    "active_mode",
    "active_server",
    "is_ours",
    "repair",
    "start",
    "stop",
    "stop_if_unused",
    "uses_local_proxy",
]
