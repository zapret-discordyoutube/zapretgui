"""What travels through the command channel. The same bytes are written by tools/zapret_cli/zapret_cli.c.

Request: length (4 bytes, little endian), then the words of the command in UTF-8, each one ended by a zero byte.
Answer: exit code (4 bytes), length (4 bytes), then the text in UTF-8.
"""

from __future__ import annotations

import struct

MAX_REQUEST_BYTES = 64 * 1024
MAX_REPLY_BYTES = 16 * 1024 * 1024


class ProtocolError(ValueError):
    """The other side sent something that is not a command or an answer."""


def _read_exact(connection, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            raise ProtocolError("соединение закрыто на середине сообщения")
        data += chunk
    return data


def encode_request(args) -> bytes:
    payload = b"".join(str(arg).encode("utf-8") + b"\0" for arg in args)
    if len(payload) > MAX_REQUEST_BYTES:
        raise ProtocolError("слишком длинная команда")
    return struct.pack("<I", len(payload)) + payload


def read_request(connection) -> list[str]:
    (size,) = struct.unpack("<I", _read_exact(connection, 4))
    if size > MAX_REQUEST_BYTES:
        raise ProtocolError("слишком длинная команда")
    if not size:
        return []
    payload = _read_exact(connection, size)
    if payload[-1:] != b"\0":
        raise ProtocolError("команда обрезана")
    try:
        return [part.decode("utf-8") for part in payload[:-1].split(b"\0")]
    except UnicodeDecodeError as exc:
        raise ProtocolError("команда не в UTF-8") from exc


def encode_reply(code: int, text: str) -> bytes:
    payload = str(text).encode("utf-8", errors="replace")[:MAX_REPLY_BYTES]
    return struct.pack("<II", int(code), len(payload)) + payload


def read_reply(connection) -> tuple[int, str]:
    code, size = struct.unpack("<II", _read_exact(connection, 8))
    if size > MAX_REPLY_BYTES:
        raise ProtocolError("слишком длинный ответ")
    return code, _read_exact(connection, size).decode("utf-8", errors="replace")


__all__ = ["MAX_REPLY_BYTES", "MAX_REQUEST_BYTES", "ProtocolError", "encode_reply", "encode_request", "read_reply", "read_request"]
