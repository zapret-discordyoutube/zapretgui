"""Commands on Linux: a Unix socket in the private folder of the user, mode 0600, and the caller's user id is checked."""

from __future__ import annotations

import os
import socket
import struct
import threading
from pathlib import Path

from platforms.linux.single_instance import runtime_dir

SOCKET_NAME = "ZapretGUI_Commands.sock"
REQUEST_TIMEOUT_S = 10.0


class _Connection:
    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock

    def recv(self, size: int) -> bytes:
        return self._sock.recv(size)

    def send(self, data: bytes) -> None:
        self._sock.sendall(data)

    def close(self) -> None:
        self._sock.close()


def _peer_uid(sock: socket.socket) -> int:
    packed = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", packed)[1]


class LinuxCommandChannel:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._listener: socket.socket | None = None
        self._closed = threading.Event()

    def _socket_path(self) -> Path:
        return self._path or runtime_dir() / SOCKET_NAME

    def open(self) -> str:
        if self._listener is not None:
            return ""
        path = self._socket_path()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            # The program holds the single-instance lock, so an existing socket file is a leftover of a dead copy.
            path.unlink(missing_ok=True)
            listener.bind(str(path))
            os.chmod(path, 0o600)
            listener.listen(8)
        except OSError as exc:
            listener.close()
            return str(exc)
        self._closed.clear()
        self._listener = listener
        return ""

    def accept(self) -> _Connection | None:
        while True:
            listener = self._listener
            if listener is None or self._closed.is_set():
                return None
            try:
                sock, _ = listener.accept()
            except OSError:
                if self._closed.is_set():
                    return None
                raise
            if self._closed.is_set():
                sock.close()
                return None
            if _peer_uid(sock) in {os.getuid(), 0}:
                sock.settimeout(REQUEST_TIMEOUT_S)  # a caller that says nothing must not hold a thread forever
                return _Connection(sock)
            sock.close()

    def connect(self) -> _Connection:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(str(self._socket_path()))
        except OSError:
            sock.close()
            raise
        return _Connection(sock)

    def close(self) -> None:
        listener, self._listener = self._listener, None
        self._closed.set()
        if listener is None:
            return
        try:
            listener.shutdown(socket.SHUT_RDWR)  # wakes the waiting accept; close alone would not
        except OSError:
            pass
        listener.close()
        self._socket_path().unlink(missing_ok=True)


__all__ = ["LinuxCommandChannel"]
