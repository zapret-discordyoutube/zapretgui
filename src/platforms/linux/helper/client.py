"""What the window uses to talk to the helper."""

from __future__ import annotations

import socket

from platforms.linux.helper.protocol import SOCKET_PATH, ProtocolError, encode, read_message



def unavailable_hint() -> str:
    """The words depend on the init system of this machine (systemd, OpenRC, sysvinit, none)."""
    from platforms.linux import init_system

    text = f"Служба обхода Zapret не запущена. Запустите её: {init_system.start_command()}"
    enable = init_system.enable_command()
    return text + (f" (чтобы она запускалась сама: {enable})." if enable else ".")


NOT_ALLOWED_HINT = "Ваш пользователь не в группе zapretgui, и служба обхода его не слушает. Выполните: sudo usermod -aG zapretgui $USER — и войдите в систему заново."


class HelperUnavailable(RuntimeError):
    """The helper cannot be reached; the text says what to do."""


class HelperClient:
    def __init__(self, path: str = SOCKET_PATH, *, timeout: float = 25.0) -> None:
        self._path = path
        self._timeout = timeout

    def call(self, op: str, **fields) -> dict:
        message = {"op": op, **fields}
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(self._timeout)
                conn.connect(self._path)
                conn.sendall(encode(message))
                answer = read_message(conn)
        except PermissionError as exc:
            raise HelperUnavailable(NOT_ALLOWED_HINT) from exc
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            raise HelperUnavailable(unavailable_hint()) from exc
        except (OSError, socket.timeout, ProtocolError) as exc:
            raise HelperUnavailable(f"Служба обхода Zapret не ответила: {exc}") from exc
        if answer is None:
            raise HelperUnavailable("Служба обхода Zapret закрыла соединение без ответа.")
        if not answer.get("ok") and "not allowed" in str(answer.get("error", "")):
            raise HelperUnavailable(NOT_ALLOWED_HINT)
        return answer

    def start(self, args: list[str], *, label: str = "") -> dict:
        return self.call("start", args=list(args), label=label)

    def stop(self) -> dict:
        return self.call("stop")

    def status(self) -> dict:
        return self.call("status")

    def cleanup(self) -> dict:
        return self.call("cleanup")

    def dns_set(self, interface: str, servers: list[str]) -> dict:
        return self.call("dns_set", interface=interface, servers=list(servers))

    def dns_flush(self) -> dict:
        return self.call("dns_flush")

    def hosts_write(self, content: str) -> dict:
        return self.call("hosts_write", content=content)
