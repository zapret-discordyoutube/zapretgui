from __future__ import annotations

import secrets
import time
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Optional, Tuple

import requests

from utils.http_session import new_session
from utils.https_dns_fallback import (
    is_name_resolution_error,
    request_with_dns_fallback,
)


# Сбои, после которых есть смысл повторить запрос в обход работающего winws2:
# соединение не установилось или оборвалось, а не сервер ответил отказом.
_ROUTE_FAILURES = (
    requests.exceptions.SSLError,
    requests.Timeout,
    requests.ConnectionError,
)
# Сколько помнить вывод о пути: «нужна пауза winws2» или «пауза не помогает».
_ROUTE_MEMORY_SEC = 30 * 60


class PremiumApiClient:
    """Typed transport for the single Zapret Premium API contract."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout: float = 10,
        health_timeout: float = 3,
    ):
        self.base_url = (base_url or "").rstrip("/")
        self.timeout = max(0.1, float(timeout))
        self.health_timeout = max(0.1, min(float(health_timeout), self.timeout))
        self._session = new_session()
        self._session.trust_env = False
        self._direct_only_until = 0.0
        self._direct_useless_until = 0.0

    @property
    def uses_direct_window(self) -> bool:
        """True, пока каждый запрос требует паузы winws2."""
        return time.monotonic() < self._direct_only_until

    def _send_routed(self, send):
        """Обычный запрос; пауза winws2 — только когда он мешает соединению.

        Ответы сервера подписаны, поэтому путь доставки на доверие не влияет.
        Остановка winws2 рвёт обход у пользователя, так что она остаётся
        запасным путём, а вывод о пути запоминается на полчаса:

        - запасной путь сработал после сбоя обычного — мешал winws2, дальше
          идём сразу напрямую и не ждём заведомо неудачную попытку;
        - запасной путь тоже не прошёл — недоступен сам сервер или сеть,
          повторные паузы winws2 ничего не дадут.
        """
        from winws_runtime.runtime.direct_network import (
            direct_network_pause_needed,
            run_with_direct_network_access,
        )

        now = time.monotonic()
        if now < self._direct_only_until:
            try:
                return run_with_direct_network_access(send)
            except _ROUTE_FAILURES:
                self._direct_only_until = 0.0
                self._direct_useless_until = time.monotonic() + _ROUTE_MEMORY_SEC
                raise
        try:
            return send()
        except _ROUTE_FAILURES:
            if now < self._direct_useless_until or not direct_network_pause_needed():
                raise
        try:
            response = run_with_direct_network_access(send)
        except _ROUTE_FAILURES:
            self._direct_useless_until = time.monotonic() + _ROUTE_MEMORY_SEC
            raise
        self._direct_only_until = time.monotonic() + _ROUTE_MEMORY_SEC
        return response

    def _url(self, endpoint: str) -> str:
        return f"{self.base_url}/{str(endpoint or '').lstrip('/')}"

    @staticmethod
    def _safe_error_code(value: Any) -> str:
        if isinstance(value, dict):
            value = value.get("code")
        code = str(value or "unknown").strip().lower()
        if not code or len(code) > 64 or not code.replace("_", "").isalnum():
            return "unknown"
        return code

    def _request(
        self,
        method: str,
        endpoint: str,
        *,
        payload: dict[str, Any] | None = None,
        nonce: str = "",
        timeout: float | None = None,
    ) -> Dict[str, Any]:
        request_timeout = self.timeout if timeout is None else max(0.1, float(timeout))

        def _send():
            return request_with_dns_fallback(
                self._session,
                method,
                self._url(endpoint),
                json=payload,
                timeout=request_timeout,
            )

        try:
            response = self._send_routed(_send)
        except requests.exceptions.SSLError:
            return {
                "success": False,
                "error": {"code": "tls_error", "retryable": True},
                "_nonce": nonce,
                "_http_status": 0,
            }
        except requests.exceptions.ConnectTimeout:
            return {
                "success": False,
                "error": {"code": "connect_timeout", "retryable": True},
                "_nonce": nonce,
                "_http_status": 0,
            }
        except requests.exceptions.ReadTimeout:
            return {
                "success": False,
                "error": {"code": "read_timeout", "retryable": True},
                "_nonce": nonce,
                "_http_status": 0,
            }
        except requests.Timeout:
            return {
                "success": False,
                "error": {"code": "timeout", "retryable": True},
                "_nonce": nonce,
                "_http_status": 0,
            }
        except requests.ConnectionError as exc:
            return {
                "success": False,
                "error": {
                    "code": "dns_error" if self._is_name_resolution_error(exc) else "network_error",
                    "retryable": True,
                },
                "_nonce": nonce,
                "_http_status": 0,
            }
        except requests.RequestException:
            return {
                "success": False,
                "error": {"code": "network_error", "retryable": False},
                "_nonce": nonce,
                "_http_status": 0,
            }
        except RuntimeError as exc:
            from winws_runtime.runtime.direct_network import DirectNetworkAccessError

            if not isinstance(exc, DirectNetworkAccessError):
                raise
            return {
                "success": False,
                "error": {"code": "winws_restore_failed", "retryable": False},
                "_nonce": nonce,
                "_http_status": 0,
            }

        try:
            data = response.json() if response.content else None
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return {
                "success": False,
                "error": {"code": "invalid_response", "retryable": response.status_code >= 500},
                "_nonce": nonce,
                "_http_status": int(response.status_code),
            }
        data["_nonce"] = nonce
        data["_http_status"] = int(response.status_code)
        data["_server_time"] = self._server_time(response)
        if response.status_code >= 400 and not isinstance(data.get("signed"), dict):
            data["success"] = False
            data["error"] = {
                "code": self._safe_error_code(data.get("error")),
                "retryable": response.status_code in {408, 429, 500, 502, 503, 504},
            }
        return data

    @staticmethod
    def _server_time(response: Any) -> int | None:
        """Часы сервера из заголовка Date: по ним считается срок кода, а не по часам ПК."""

        try:
            value = response.headers.get("Date")
            return int(parsedate_to_datetime(value).timestamp()) if value else None
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _is_name_resolution_error(exc: BaseException) -> bool:
        return is_name_resolution_error(exc)

    def get_status(self) -> Optional[Dict[str, Any]]:
        # Health-check не должен ждать полный срок мутационного запроса.
        # Он не меняет состояние и используется только для быстрой индикации.
        return self._request("GET", "status", timeout=self.health_timeout)

    def post_pair_start(
        self,
        *,
        request_id: str,
        device_id: str,
        device_name: str | None = None,
    ) -> Tuple[Dict[str, Any], str]:
        nonce = secrets.token_urlsafe(16)
        return (
            self._request(
                "POST",
                "pairings/start",
                payload={
                    "request_id": request_id,
                    "device_id": device_id,
                    "device_name": device_name,
                    "nonce": nonce,
                },
                nonce=nonce,
            ),
            nonce,
        )

    def post_pair_finish(
        self,
        *,
        request_id: str,
        device_id: str,
        pairing_id: str,
    ) -> Tuple[Dict[str, Any], str]:
        nonce = secrets.token_urlsafe(16)
        return (
            self._request(
                "POST",
                "pairings/finish",
                payload={
                    "request_id": request_id,
                    "device_id": device_id,
                    "pairing_id": pairing_id,
                    "nonce": nonce,
                },
                nonce=nonce,
            ),
            nonce,
        )

    def post_check(
        self, *, request_id: str, device_id: str, device_token: str
    ) -> Tuple[Dict[str, Any], str]:
        nonce = secrets.token_urlsafe(16)
        return (
            self._request(
                "POST",
                "devices/status",
                payload={
                    "request_id": request_id,
                    "device_id": device_id,
                    "device_token": device_token,
                    "nonce": nonce,
                },
                nonce=nonce,
            ),
            nonce,
        )

    def post_revoke(
        self,
        *,
        request_id: str,
        device_id: str,
        binding_id: str,
        binding_generation: int,
        device_token: str,
    ) -> Tuple[Dict[str, Any], str]:
        nonce = secrets.token_urlsafe(16)
        return (
            self._request(
                "POST",
                "devices/revoke",
                payload={
                    "request_id": request_id,
                    "device_id": device_id,
                    "binding_id": binding_id,
                    "binding_generation": int(binding_generation),
                    "device_token": device_token,
                    "nonce": nonce,
                },
                nonce=nonce,
            ),
            nonce,
        )


__all__ = ["PremiumApiClient"]
