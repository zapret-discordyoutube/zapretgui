"""Сброс соединений браузеров, открытых, пока обход не работал.

Пока движок обхода выключен (перезапуск, обновление установщиком, «Стоп» и снова «Старт»), браузер
открывает соединения без обхода. Провайдер их помечает, и после запуска движка они висят: оркестратор
видит соединение только с начала, а это началось без него (владелец 2026-12-18: вкладка Kick висела
после обновления, пока её не обновили). После запуска движка программа закрывает такие соединения
браузеров к порту 443, и браузер сразу открывает новые — уже через обход.

Windows умеет закрыть чужое соединение TCP только по IPv4 (SetTcpEntry с состоянием DELETE_TCB, нужны
права администратора — они у программы есть). Соединения IPv6 так закрыть нельзя; их браузер
переоткроет сам по своему тайм-ауту.
"""

from __future__ import annotations

import socket

from log.log import log

__all__ = ["BROWSERS", "reset_browser_connections"]

BROWSERS = frozenset({
    "chrome.exe", "msedge.exe", "firefox.exe", "browser.exe", "opera.exe", "brave.exe", "vivaldi.exe",
    "chromium.exe", "librewolf.exe", "waterfox.exe", "thorium.exe", "discord.exe",
})
_MIB_TCP_STATE_ESTAB = 5



def _port(value: int) -> int:
    return socket.ntohs(value & 0xFFFF)


def reset_browser_connections(*, process_names: dict[int, str] | None = None, table=None, close=None) -> int:
    """Закрыть установленные IPv4-соединения браузеров к порту 443. Возвращает, сколько закрыто."""
    try:
        if process_names is None:
            from platforms import current as current_platform

            process_names = {int(pid): str(name or "").lower() for pid, name in current_platform().processes.list_processes()}
        if table is None or close is None:
            from platforms.windows.tcp_table import delete_tcp_entry, ipv4_tcp_table

            table = table or ipv4_tcp_table
            close = close or delete_tcp_entry
        rows = table()
        closed = 0
        for row in rows:
            state, _laddr, _lport, _raddr, rport, pid = row
            if state != _MIB_TCP_STATE_ESTAB or _port(rport) != 443:
                continue
            if process_names.get(int(pid), "") not in BROWSERS:
                continue
            if close(row):
                closed += 1
        if closed:
            log(f"Обход запущен: закрыто {closed} соединений браузеров, открытых без обхода — браузер откроет их заново", "INFO")
        return closed
    except Exception as e:
        log(f"Соединения браузеров не сброшены: {e}", "DEBUG")
        return 0
