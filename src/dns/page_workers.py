"""Фоновые воркеры страницы DNS.

Каждый воркер получает готовое действие DNS-слоя (callable из фасада),
выполняет его вне UI-потока и отдаёт результат сигналом с request_id.
Виджеты воркеры не трогают.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QThread, pyqtSignal

from log.log import log


class DnsPageLoadWorker(QThread):
    """Загрузка состояния страницы: loaded(request_id, DnsState)."""

    loaded = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, load_state: Callable[[], Any], parent=None):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._load_state = load_state

    def run(self) -> None:
        try:
            state = self._load_state()
        except Exception as exc:
            log(f"DnsPageLoadWorker: не удалось загрузить адаптеры: {exc}", "ERROR")
            self.failed.emit(self._request_id, str(exc))
            return
        self.loaded.emit(self._request_id, state)


class DnsLatencyWorker(QThread):
    """Замер скорости DNS-серверов в фоне: completed(request_id, DnsLatencyReport)."""

    completed = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, *, servers, measure_dns_latency: Callable[[list], Any], parent=None):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._servers = [str(item) for item in (servers or ()) if str(item or "").strip()]
        self._measure_dns_latency = measure_dns_latency

    def run(self) -> None:
        try:
            report = self._measure_dns_latency(self._servers)
        except Exception as exc:
            log(f"DnsLatencyWorker: ошибка замера скорости DNS: {exc}", "ERROR")
            self.failed.emit(self._request_id, str(exc))
            return
        self.completed.emit(self._request_id, report)


class DnsAnsweringWorker(QThread):
    """Кто на самом деле отвечает на DNS-запросы: completed(request_id, dns.answering.Answering)."""

    completed = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, *, address: str, check_dns_answering: Callable[[str], Any], parent=None):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._address = str(address or "")
        self._check_dns_answering = check_dns_answering

    def run(self) -> None:
        try:
            result = self._check_dns_answering(self._address)
        except Exception as exc:
            log(f"DnsAnsweringWorker: не удалось узнать, кто отвечает на DNS: {exc}", "DEBUG")
            self.failed.emit(self._request_id, str(exc))
            return
        self.completed.emit(self._request_id, result)


class DnsFlushCacheWorker(QThread):
    completed = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(
        self,
        request_id: int,
        *,
        language: str = "ru",
        flush_dns_cache: Callable[[], Any],
        parent=None,
    ):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._language = str(language or "ru")
        self._flush_dns_cache = flush_dns_cache

    def run(self) -> None:
        from dns import page_plans as dns_page_plans

        try:
            result = self._flush_dns_cache()
            plan = dns_page_plans.build_flush_dns_cache_result_plan(
                success=bool(result.success),
                message=str(result.message or ""),
                language=self._language,
            )
        except Exception as exc:
            log(f"DnsFlushCacheWorker: ошибка сброса DNS кэша: {exc}", "ERROR")
            self.failed.emit(self._request_id, str(exc))
            return
        self.completed.emit(self._request_id, plan)


class DnsIspWarningWorker(QThread):
    """Решает, показать ли совет про DNS провайдера (один раз за установку)."""

    completed = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(
        self,
        request_id: int,
        *,
        adapters,
        language: str = "ru",
        is_isp_dns_warning_shown: Callable[[], bool],
        mark_isp_dns_warning_shown: Callable[[], Any],
        parent=None,
    ):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._adapters = tuple(adapters or ())
        self._language = str(language or "ru")
        self._is_isp_dns_warning_shown = is_isp_dns_warning_shown
        self._mark_isp_dns_warning_shown = mark_isp_dns_warning_shown

    def run(self) -> None:
        from dns import page_plans as dns_page_plans

        try:
            plan = dns_page_plans.build_isp_dns_warning_plan(
                self._adapters,
                warning_already_shown=self._is_isp_dns_warning_shown(),
                language=self._language,
            )
            if plan.should_show:
                self._mark_isp_dns_warning_shown()
        except Exception as exc:
            log(f"DnsIspWarningWorker: ошибка подготовки предупреждения ISP DNS: {exc}", "ERROR")
            self.failed.emit(self._request_id, str(exc))
            return
        self.completed.emit(self._request_id, plan)


class DnsCustomServerWorker(QThread):
    """Действие со своими DNS — сохранить, удалить, создать копию.

    completed(request_id, CustomServerResult). Сохранение сервера с одним
    адресом DoH ищет его IP-адреса в сети, поэтому действие получает объект
    отмены: stop() обрывает незаконченные сетевые запросы.
    """

    completed = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, *, action: Callable[..., Any], parent=None):
        super().__init__(parent)
        from utils.socket_cancel import SocketCancel

        self._request_id = int(request_id)
        self._action = action
        self._cancel = SocketCancel()

    def stop(self) -> None:
        self._cancel.cancel()

    def run(self) -> None:
        try:
            result = self._action(self._cancel)
        except Exception as exc:
            log(f"DnsCustomServerWorker: действие со своим DNS не выполнено: {exc}", "ERROR")
            self.failed.emit(self._request_id, str(exc))
            return
        self.completed.emit(self._request_id, result)


class DnsApplyWorker(QThread):
    # Ждёт ответов сервера и движка до минуты; сама запись DNS идёт под unbroken, а поднятый зря движок уберёт repair.
    EXIT_MAY_CUT = True

    """Применяет DNS и перечитывает адаптеры: completed(request_id, {"plan", "state"})."""

    completed = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, *, apply: Callable[[], Any], parent=None):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._apply = apply

    def run(self) -> None:
        try:
            result = self._apply()
        except Exception as exc:
            log(f"DnsApplyWorker: DNS не применён: {exc}", "ERROR")
            self.failed.emit(self._request_id, str(exc))
            return
        self.completed.emit(self._request_id, result)
