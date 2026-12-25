"""The client on Linux: ``zapret-cli status`` = ``zapretgui --cli status``. It loads nothing of the program but the channel.

Windows has its own small client, exe\\zapret-cli.exe: Zapret.exe is a window program and cannot answer into a console.
"""

from __future__ import annotations

import sys

from cli.model import EXIT_FAILED, EXIT_NOT_RUNNING
from cli.protocol import ProtocolError, encode_request, read_reply


def main(args: list[str], *, channel=None, out=None, err=None) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    if channel is None:
        from platforms import current

        channel = current().command_channel
    try:
        connection = channel.connect()
    except OSError as exc:
        print(f"Zapret не запущен или не принимает команды: {exc}", file=err)
        return EXIT_NOT_RUNNING
    try:
        connection.send(encode_request(args))
        code, text = read_reply(connection)
    except (OSError, ProtocolError) as exc:
        print(f"Программа не ответила: {exc}", file=err)
        return EXIT_FAILED
    finally:
        connection.close()
    print(text, file=out)
    return code


__all__ = ["main"]
