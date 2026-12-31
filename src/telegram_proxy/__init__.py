# telegram_proxy/__init__.py
"""Telegram WebSocket Proxy — routes Telegram traffic through WSS to bypass IP blocks.

Public API:
    from telegram_proxy import TelegramProxyRuntime

    runtime = TelegramProxyRuntime(port=1353, mode="socks5")
    runtime.start()
    runtime.stop()
    print(runtime.is_running)
    print(runtime.stats)
"""

import asyncio
import logging
import os
import re
import socket
import time
import traceback
import threading
from dataclasses import dataclass
from typing import Optional, Callable

from log.log import log as app_log
from telegram_proxy.loop_wakeup import is_wakeup_lost, revive_wakeup
from telegram_proxy.wss_proxy import CloudflareFallbackConfig, TelegramWSProxy, ProxyStats, UpstreamProxyConfig, _is_address_in_use_error
from telegram_proxy.proxy.upstream_controller import UpstreamRuntimeSnapshot
from utils.hidden_errors import hidden_error

log = logging.getLogger("tg_proxy")

# Default port
DEFAULT_PORT = 1353


def _is_ignorable_transport_reset_error(exc: BaseException | None) -> bool:
    if not isinstance(exc, ConnectionResetError):
        return False
    winerror = getattr(exc, "winerror", None)
    errno = getattr(exc, "errno", None)
    return winerror == 10054 or errno == 10054


def _is_proactor_connection_lost_callback(context: dict) -> bool:
    message = str(context.get("message") or "")
    handle = str(context.get("handle") or "")
    callback_name = "_ProactorBasePipeTransport._call_connection_lost"
    return callback_name in message or callback_name in handle


def _is_failed_accept(context: dict) -> bool:
    """asyncio не смог принять соединение и сейчас закроет слушающий сокет (ProactorEventLoop)."""
    return str(context.get("message") or "") == "Accept failed on a socket" and isinstance(
        context.get("exception"), OSError
    )


def _is_ignorable_asyncio_loop_exception(context: dict) -> bool:
    exception = context.get("exception")
    if isinstance(exception, OSError) and "accept_coro" in repr(context.get("future")):
        # та же неудачная попытка приёма, о которой asyncio сообщает ещё раз, когда её результат никто не забрал
        return True
    if isinstance(exception, OSError) and _is_proactor_connection_lost_callback(context):
        # соединение уже потеряно, Windows лишь закрывает сокет: любой OSError здесь (10053, 10057, 64, 1236…) —
        # тот же сетевой сброс. Автоотчёты 2026-12-21: 431 запись «…_call_connection_lost()» за день у одного
        # человека, каждая ещё и красным уведомлением
        return True
    protocol = context.get("protocol")
    transport = context.get("transport")
    if protocol is None and transport is None:
        return False
    return _is_ignorable_transport_reset_error(exception)


def _install_loop_exception_handler(
    loop: asyncio.AbstractEventLoop,
    *,
    on_log: Optional[Callable[[str], None]] = None,
    on_failed_accept: Optional[Callable[[], None]] = None,
) -> None:
    def _emit_proxy_loop_context(prefix: str, context: dict) -> None:
        if on_log is None:
            return
        try:
            message = str(context.get("message") or "").strip() or "asyncio loop exception"
            exception = context.get("exception")
            if exception is not None:
                details = "".join(
                    traceback.format_exception(
                        type(exception),
                        exception,
                        exception.__traceback__,
                    )
                ).strip()
                on_log(f"{prefix}: {message}\n{details}")
                return
            on_log(f"{prefix}: {message}")
        except Exception:
            hidden_error()

    def _handler(current_loop: asyncio.AbstractEventLoop, context: dict) -> None:
        if is_wakeup_lost(context):
            revived = revive_wakeup(current_loop)
            if on_log is not None:
                try:
                    exception = context.get("exception")
                    on_log(f"Telegram Proxy: Windows оборвала внутреннюю связь прокси ({type(exception).__name__}: {exception}), "
                           + ("связь заведена заново" if revived else "заново она пока не заводится, пробуем через секунду"))
                except Exception:
                    hidden_error()
            return
        if _is_failed_accept(context) and on_failed_accept is not None:
            # клиент ушёл, пока его принимали ([WinError 64]); asyncio после этого закрывает слушающий сокет,
            # и прокси переставал принимать соединения (автоотчёты 2026-12-21): порт открывается заново
            if on_log is not None:
                try:
                    exception = context.get("exception")
                    on_log(f"Telegram Proxy: приём соединения сорвался ({type(exception).__name__}: {exception}), "
                           "порт открывается заново")
                except Exception:
                    hidden_error()
            on_failed_accept()
            return
        if _is_ignorable_asyncio_loop_exception(context):
            if on_log is not None:
                try:
                    on_log(
                        "Telegram Proxy: удалённая сторона закрыла соединение "
                        f"({type(context.get('exception')).__name__}: {context.get('exception')}), "
                        "это скрыто как сетевой сброс"
                    )
                except Exception:
                    hidden_error()
            return
        _emit_proxy_loop_context("Proxy loop exception", context)
        current_loop.default_exception_handler(context)

    loop.set_exception_handler(_handler)


def _route_health_path():
    """Где помнить подавленные маршруты WSS между запусками (служебный кэш)."""
    try:
        from config.runtime_layout import APPLICATION_PATHS

        return APPLICATION_PATHS.tmp_dir / "tg_proxy_route_health.json"
    except Exception:
        hidden_error()
        return None


def _where(thread: Optional[threading.Thread]) -> str:
    """На чём стоит поток прокси: единственный способ узнать это по чужому журналу."""
    from log.live_stack import thread_places

    try:
        places = thread_places(thread.ident, 6) if thread is not None else []
    except Exception:
        hidden_error()
        places = []
    if not places:
        return ""
    return ", его поток: " + " ← ".join(f"{re.split(r'[\\/]', name)[-1]}:{line} {func}" for name, line, func in places)


_WSAEACCES = 10013
_OTHER_PORTS = (10808, 11353, 21353, 31353, 41353)


def _windows_code(error: BaseException) -> int:
    """Код Windows. asyncio при открытии порта пересобирает ошибку, и код остаётся только в её тексте: «[winerror 10013]»."""
    code = getattr(error, "winerror", None)
    if not code:
        found = re.search(r"winerror (\d+)", str(error), re.IGNORECASE)
        code = int(found.group(1)) if found else 0
    return int(code)


def _can_open(host: str, port: int) -> bool:
    try:
        with socket.create_server((host, port), family=socket.AF_INET6 if ":" in host else socket.AF_INET):
            return True
    except OSError:
        return False


def _start_error_words(error: BaseException, host: str, port: int) -> str:
    code = _windows_code(error)
    if not isinstance(error, OSError) or not (_is_address_in_use_error(error) or code == _WSAEACCES):
        return f"{type(error).__name__}: {error}"
    pid, name = _port_holder(port)
    if pid == os.getpid():
        return f"порт {port} ещё держит прежний запуск прокси. Повторите через несколько секунд"
    if pid:
        return f"порт {port} занят программой {name} (PID {pid}). Закройте её или выберите другой порт"
    # открыть порт нельзя, а слушателя нет: Windows отдала его под Hyper-V, WSL или Docker (список меняется при каждом включении
    # компьютера). Первые отчёты 22.0.1.153: трое за десять минут, прокси молча не работал с самого запуска
    why = "Windows держит за собой (так бывает из-за Hyper-V, WSL и Docker)" if code == _WSAEACCES else "занят другой программой"
    free = next((other for other in _OTHER_PORTS if other != port and _can_open(host, other)), 0)
    advice = f", например {free}: он свободен," if free else ""
    return f"порт {port} {why}. Выберите другой порт{advice} и добавьте прокси в Telegram заново"


def _port_holder(port: int) -> tuple[int, str]:
    """Кто слушает порт: номер процесса и его имя. (0, "") — не узнать."""
    import psutil

    try:
        for item in psutil.net_connections(kind="tcp"):
            if item.status == psutil.CONN_LISTEN and item.laddr and item.laddr.port == port and item.pid:
                return item.pid, psutil.Process(item.pid).name()
    except Exception:
        hidden_error()
    return 0, ""


class TelegramProxyRuntime:
    """Thread-safe runtime wrapper for the Telegram WSS proxy.

    Runs the asyncio event loop in a dedicated daemon thread.
    Safe to call start/stop from any thread (e.g., PyQt GUI thread).
    """

    def __init__(
        self,
        port: int = DEFAULT_PORT,
        mode: str = "socks5",
        on_log: Optional[Callable[[str], None]] = None,
        on_upstream_state: Optional[Callable[[UpstreamRuntimeSnapshot], None]] = None,
        host: str = "127.0.0.1",
        upstream_config: Optional[UpstreamProxyConfig] = None,
        cloudflare_config: Optional[CloudflareFallbackConfig] = None,
        mtproxy_secret: str = "",
        dc_endpoint_overrides: Optional[dict[int, str]] = None,
        pool_size: int = 4,
        buffer_kb: int = 256,
        fake_tls_domain: str = "",
        proxy_protocol: bool = False,
    ):
        self._port = port
        self._mode = mode
        self._on_log = on_log
        self._on_upstream_state = on_upstream_state
        self._host = host
        self._upstream_config = upstream_config
        self._cloudflare_config = cloudflare_config
        self._mtproxy_secret = str(mtproxy_secret or "")
        self._dc_endpoint_overrides = dict(dc_endpoint_overrides or {})
        self._pool_size = int(pool_size)
        self._buffer_kb = int(buffer_kb)
        self._fake_tls_domain = str(fake_tls_domain or "")
        self._proxy_protocol = bool(proxy_protocol)
        self._proxy: Optional[TelegramWSProxy] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._started = threading.Event()
        self.start_error = ""  # почему прокси не запустился, словами для человека

    @property
    def is_running(self) -> bool:
        return self._proxy is not None and self._proxy.is_running

    @property
    def stats(self) -> Optional[ProxyStats]:
        return self._proxy.stats if self._proxy else None

    @property
    def upstream_state(self) -> Optional[UpstreamRuntimeSnapshot]:
        proxy = self._proxy
        return proxy.upstream_state if proxy else None

    @property
    def port(self) -> int:
        return self._port

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def host(self) -> str:
        return self._host

    def start(self) -> bool:
        """Start the proxy in a background thread. Non-blocking.

        Returns True if started successfully, False if already running.
        """
        if self.is_running:
            return False

        self._loop = asyncio.new_event_loop()
        self._proxy = TelegramWSProxy(
            port=self._port,
            mode=self._mode,
            on_log=self._on_log,
            on_upstream_state=self._on_upstream_state,
            host=self._host,
            upstream_config=self._upstream_config,
            cloudflare_config=self._cloudflare_config,
            mtproxy_secret=self._mtproxy_secret,
            dc_endpoint_overrides=self._dc_endpoint_overrides,
            pool_size=self._pool_size,
            buffer_kb=self._buffer_kb,
            fake_tls_domain=self._fake_tls_domain,
            proxy_protocol=self._proxy_protocol,
            route_health_path=_route_health_path(),
        )
        self._started.clear()
        self.start_error = ""
        self._thread = threading.Thread(
            target=self._run_loop,
            name="tg-proxy-loop",
            daemon=True,
        )
        self._thread.start()
        # Wait for the server to actually start (max 5 seconds)
        answered = self._started.wait(timeout=5.0)
        if not self.is_running and not self.start_error:
            self.start_error = "прокси закрылся сразу после запуска" if answered else f"прокси не ответил за 5 с{_where(self._thread)}"
        return self.is_running

    def stop(self) -> None:
        """Stop the proxy. Non-blocking with short timeout."""
        loop = self._loop
        proxy = self._proxy
        thread = self._thread

        # Clear refs first to prevent re-entrant calls
        self._loop = None
        self._proxy = None
        self._thread = None

        if not loop or not proxy:
            return

        asked_at = time.monotonic()
        try:
            if loop.is_running():
                future = asyncio.run_coroutine_threadsafe(proxy.stop(), loop)
                try:
                    future.result(timeout=2.0)
                except Exception:
                    hidden_error()
                loop.call_soon_threadsafe(loop.stop)
        except RuntimeError:
            # Loop already closed
            pass

        if thread and thread.is_alive():
            thread.join(timeout=1.0)
            if thread.is_alive():
                # пока он жив, порт занят, и следующий запуск не выйдет (отчёты 22.0.1.142-152: «Стоп» 3,0 с, потом отказ)
                app_log(f"Telegram Proxy: прокси не остановился за {time.monotonic() - asked_at:.1f} с{_where(thread)}", "WARNING")

    def update_config(self, port: int = None, mode: str = None, host: str = None,
                      upstream_config: Optional[UpstreamProxyConfig] = None,
                      cloudflare_config: Optional[CloudflareFallbackConfig] = None,
                      mtproxy_secret: Optional[str] = None,
                      dc_endpoint_overrides: Optional[dict[int, str]] = None,
                      pool_size: Optional[int] = None,
                      buffer_kb: Optional[int] = None,
                      fake_tls_domain: Optional[str] = None,
                      proxy_protocol: Optional[bool] = None) -> None:
        """Update config. Requires restart to take effect."""
        if port is not None:
            self._port = port
        if mode is not None:
            self._mode = mode
        if host is not None:
            self._host = host
        if upstream_config is not None:
            self._upstream_config = upstream_config
        if cloudflare_config is not None:
            self._cloudflare_config = cloudflare_config
        if mtproxy_secret is not None:
            self._mtproxy_secret = str(mtproxy_secret or "")
        if dc_endpoint_overrides is not None:
            self._dc_endpoint_overrides = dict(dc_endpoint_overrides or {})
        if pool_size is not None:
            self._pool_size = int(pool_size)
        if buffer_kb is not None:
            self._buffer_kb = int(buffer_kb)
        if fake_tls_domain is not None:
            self._fake_tls_domain = str(fake_tls_domain or "")
        if proxy_protocol is not None:
            self._proxy_protocol = bool(proxy_protocol)

    def apply_upstream_config(self, upstream_config: Optional[UpstreamProxyConfig]) -> bool:
        """Горячая замена upstream-конфига в работающем прокси.

        Возвращает True, если конфиг передан в loop прокси; False — если
        прокси не запущен (тогда нужен обычный start с новыми настройками).
        """
        loop = self._loop
        proxy = self._proxy
        if loop is None or proxy is None or not self.is_running:
            return False
        self._upstream_config = upstream_config
        try:
            loop.call_soon_threadsafe(proxy.apply_upstream_config, upstream_config)
        except RuntimeError:
            return False
        return True

    def restart(self) -> bool:
        """Restart with current config."""
        self.stop()
        return self.start()

    def _run_loop(self) -> None:
        """Run the asyncio event loop in a dedicated thread."""
        loop = self._loop
        if loop is None:
            self._started.set()
            return
        asyncio.set_event_loop(loop)
        proxy = self._proxy

        def _reopen_listener() -> None:
            # asyncio закроет сокет сразу после этого обработчика: открываем заново уже следующим шагом цикла
            if proxy is not None:
                loop.create_task(proxy.reopen_listener())

        _install_loop_exception_handler(loop, on_log=self._on_log, on_failed_accept=_reopen_listener)
        try:
            if proxy is not None:
                loop.run_until_complete(proxy.start())
            self._started.set()
            loop.run_forever()
        except Exception as e:
            self.start_error = _start_error_words(e, self._host, self._port)
            # Log bind errors so they aren't silently swallowed
            if self._on_log:
                try:
                    self._on_log(f"Proxy start failed: {type(e).__name__}: {e}")
                except Exception:
                    hidden_error()
            # _started.set() is called in finally block below
        finally:
            # All cleanup in individual try/except to never crash
            if loop is not None and not loop.is_closed():
                try:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(
                            asyncio.gather(*pending, return_exceptions=True)
                        )
                except Exception:
                    hidden_error()
                try:
                    loop.run_until_complete(loop.shutdown_asyncgens())
                except Exception:
                    hidden_error()
                try:
                    loop.close()
                except Exception:
                    hidden_error()
            self._started.set()
