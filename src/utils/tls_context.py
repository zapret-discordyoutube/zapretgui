"""Общий на всю программу клиент TLS: сертификаты Windows читаются один раз.

`ssl.create_default_context()` в Windows перебирает всё хранилище сертификатов — около 12 мс счёта. Загрузчик обновления
делал это на каждый файл в каждом из своих потоков, и пока окно на экране (короткий интервал переключения потоков, см.
ui.gui_thread_priority), толпа таких потоков занимала все ядра и останавливала программу: отчёты 2026-12-24, 612 остановок
у 142 человек. Контекст можно использовать из многих потоков сразу, менять после выдачи нельзя.
"""

from __future__ import annotations

import ssl
import threading

_lock = threading.Lock()
_contexts: dict[bool, ssl.SSLContext] = {}


def client_context(verify: bool = True) -> ssl.SSLContext:
    """Готовый клиент. ``verify=False`` — сертификат не проверяется, поэтому хранилище и не читается."""
    with _lock:
        context = _contexts.get(verify)
        if context is None:
            if verify:
                context = ssl.create_default_context()
            else:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            _contexts[verify] = context
        return context


__all__ = ["client_context"]
