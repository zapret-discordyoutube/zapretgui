"""Метки времени TCP (RFC 7323) в Windows: включаются, чтобы стратегии с tcp_ts работали.

Стратегии с подменой метки времени (tcp_ts=…, 83 стратегии каталога) прячут поддельный пакет от сервера сдвинутой
меткой: сервер отбрасывает пакет со старой меткой (PAWS). Windows по умолчанию меток не ставит, и тогда метки у
подделки нет вовсе: она доходит до сервера и портит начало защищённого соединения (ZAP-3928-FC25-0688 2026-12-21:
google.com — SSL_ERROR_BAD_MAC_READ; win10: curl 0 из 3 без меток, 3 из 3 с метками). Владелец 2026-12-21: включать
всем, принудительно. Linux, macOS и Android ставят метки всегда; цена — 12 байт в заголовке пакета.
"""

from __future__ import annotations

import re
import subprocess
import threading

_lock = threading.Lock()
_done = False
_STATE = re.compile(r"1323[^:]*:\s*(\S+)")


def _netsh(*args: str, timeout: float = 10.0) -> str:
    from utils.subproc import get_system_exe

    completed = subprocess.run(
        [get_system_exe("netsh.exe"), "int", "tcp", *args],
        capture_output=True, text=True, encoding="oem", errors="replace", timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return str(completed.stdout or "")


def state(answer: list[str] | None = None) -> str:
    """«enabled», «disabled» или "" (не узнать); в ``answer`` — что сказал netsh, для журнала."""
    text = _netsh("show", "global")
    if answer is not None:
        answer[:] = [" ".join(text.split())]
    match = _STATE.search(text)
    word = match.group(1).strip().lower() if match else ""
    if word.startswith(("enabled", "включ")):
        return "enabled"
    if word.startswith(("disabled", "отключ", "выключ")):
        return "disabled"
    return ""


def ensure_enabled(log=None) -> bool:
    """Включить метки, если выключены; один раз за запуск программы. True — включены (или были)."""
    global _done
    with _lock:
        if _done:
            return True
        try:
            before = state()
            if before != "enabled":
                said = " ".join(_netsh("set", "global", "timestamps=enabled").split())
                shown: list[str] = []
                after = state(shown)
                if log is not None:
                    if after == "enabled":
                        log("Метки времени TCP включены: стратегии с tcp_ts теперь прячут подделку от сервера", "INFO")
                    else:
                        # Без ответа netsh причину не узнать: на Windows 11 сборки 26300 было «?» и до, и после.
                        log(f"Метки времени TCP включить не удалось (было: {before or '?'}, стало: {after or '?'}); netsh "
                            f"ответил: «{said[:200]}»; показал: «{(shown or [''])[0][:600]}»", "WARNING")
                ok = after == "enabled"
            else:
                ok = True
        except Exception as exc:
            if log is not None:
                log(f"Метки времени TCP не проверены: {exc}", "WARNING")
            ok = False
        _done = True  # не повторять при каждом запуске движка: одна попытка за запуск программы
        return ok


__all__ = ["ensure_enabled", "state"]
