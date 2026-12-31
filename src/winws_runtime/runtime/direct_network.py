from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar
from utils.hidden_errors import hidden_error


T = TypeVar("T")


class DirectNetworkAccessError(RuntimeError):
    """winws2 could not provide and then safely restore a direct network window."""


def run_with_direct_network_access(operation: Callable[[], T]) -> T:
    """Run one network operation outside an active winws2 process.

    The active runner owns its process lifecycle.  This boundary only locates
    that owner; winws1 and an inactive runtime need no pause.
    """

    if not callable(operation):
        raise TypeError("operation must be callable")

    from platforms import current as current_platform

    runner = current_platform().engine.current_runner()
    execute_direct = getattr(runner, "run_with_direct_network_access", None)
    if not callable(execute_direct):
        return operation()
    return execute_direct(operation)


def direct_network_pause_needed() -> bool:
    """True, если прямой запрос сейчас потребует остановить работающий winws2."""

    from platforms import current as current_platform

    runner = current_platform().engine.current_runner()
    if not callable(getattr(runner, "run_with_direct_network_access", None)):
        return False
    is_running = getattr(runner, "is_running", None)
    if not callable(is_running):
        return False
    try:
        return bool(is_running())
    except Exception:
        hidden_error()
        return False


__all__ = [
    "DirectNetworkAccessError",
    "direct_network_pause_needed",
    "run_with_direct_network_access",
]
