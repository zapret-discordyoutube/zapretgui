"""Почему браузер отверг ответ сайта и без обхода: программа смотрит сертификат сама.

Отчёт 22.0.1.90 (2026-12-23): 187 «неудач стратегий» на zws1.web.telegram.org. Стратегии ни при чём: чужой список в файле
hosts ведёт это имя на 149.154.167.220, а сервер там показывает сертификат для *.telegram.org. В TLS 1.3 код отказа
браузера зашифрован, поэтому причину видно, только если посмотреть на сертификат.
"""

from __future__ import annotations

import socket
import ssl
from collections.abc import Callable

from utils.tls_context import client_context

__all__ = ["hosts_line_ip", "look"]

_MISMATCH, _EXPIRED = 62, 10  # коды проверки OpenSSL


def hosts_line_ip(name: str, text: str | None = None) -> str:
    """Куда файл hosts ведёт это имя (Windows берёт первую строку); "" — такой строки нет."""
    if text is None:
        from hosts.hosts import safe_read_hosts_file

        text = safe_read_hosts_file() or ""
    wanted = name.casefold()
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) > 1 and wanted in (part.casefold() for part in parts[1:]):
            return parts[0]
    return ""


def _verify(ip: str, name: str, port: int, timeout: float) -> int | None:
    """0 — сертификат подходит, код OpenSSL — не подходит, None — соединение не дошло до проверки."""
    try:
        with socket.create_connection((ip, port), timeout=timeout) as raw:
            with client_context().wrap_socket(raw, server_hostname=name):
                return 0
    except ssl.SSLCertVerificationError as exc:
        return int(exc.verify_code or -1)
    except (OSError, ssl.SSLError, ValueError):
        return None


def look(ip: str, name: str, *, port: int = 443, timeout: float = 5.0,
         verify: Callable[..., int | None] = _verify, info: Callable[..., dict] | None = None, hosts_text: str | None = None) -> dict:
    """Поля для события browser_refuses: cert — ok / foreign / expired / untrusted / "" (не узнать), cert_for — для кого он,
    cert_by — кто выпустил, hosts_line — имя ведёт сюда файл hosts."""
    code = verify(ip, name, port, timeout)
    found: dict = {"cert": "" if code is None else "ok" if code == 0 else "foreign" if code == _MISMATCH else "expired" if code == _EXPIRED else "untrusted"}
    if code:
        if info is None:
            from orchestra.address_fallback import certificate_info as info
        fields = info(ip, name, port=port)
        names = [str(value) for kind, value in fields.get("subjectAltName", ()) if kind == "DNS"]
        issuer = {key: value for part in fields.get("issuer", ()) for key, value in part}
        found["cert_for"] = ", ".join(names[:3])
        found["cert_by"] = str(issuer.get("commonName") or issuer.get("organizationName") or "")
    if hosts_line_ip(name, hosts_text).strip("[]").casefold() == ip.strip("[]").casefold():
        found["hosts_line"] = True
    from reports import features

    features.refused_certificate(name, ip, found["cert"], cert_for=found.get("cert_for", ""), by_hosts=bool(found.get("hosts_line")))
    return found
