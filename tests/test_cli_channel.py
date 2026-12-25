"""From the words of a caller to the program and back, over the real socket of the Linux platform."""

from __future__ import annotations

import io
import os
import re
import socket
import struct
import sys
from pathlib import Path

import pytest

from cli import client
from cli.model import EXIT_NOT_RUNNING, EXIT_USAGE
from cli.protocol import ProtocolError, encode_reply, encode_request, read_reply, read_request
from cli.server import CommandServer

ROOT = Path(__file__).resolve().parents[1]
linux_only = pytest.mark.skipif(sys.platform == "win32", reason="the socket channel is for Linux")


class Bytes:
    """A connection that gives its bytes in small pieces, as a real one may."""

    def __init__(self, data: bytes, step: int = 3) -> None:
        self._stream = io.BytesIO(data)
        self._step = step

    def recv(self, size: int) -> bytes:
        return self._stream.read(min(size, self._step))


@pytest.mark.parametrize("args", ([], ["status"], ["preset", "select", "Дефолт · v1 (game filter)"], ["a", "", "b"]))
def test_a_request_survives_the_way(args) -> None:
    assert read_request(Bytes(encode_request(args))) == args


def test_an_answer_survives_the_way() -> None:
    assert read_reply(Bytes(encode_reply(4, "не дождались\nвторая строка"))) == (4, "не дождались\nвторая строка")


@pytest.mark.parametrize("data", (b"", b"\x05\x00", struct.pack("<I", 5) + b"ab", struct.pack("<I", 2) + b"ab", struct.pack("<I", 1 << 30)))
def test_a_broken_request_is_refused(data) -> None:
    with pytest.raises(ProtocolError):
        read_request(Bytes(data))


class EchoDispatcher:
    def execute(self, args):
        return 7, "|".join(args)


@pytest.fixture
def channel(tmp_path):
    from platforms.linux.command_channel import LinuxCommandChannel

    folder = Path("/tmp") / f"zg-cli-{os.getpid()}"  # a Unix socket path must be short
    folder.mkdir(exist_ok=True)
    found = LinuxCommandChannel(folder / "c.sock")
    yield found
    found.close()
    folder.rmdir()


@linux_only
def test_the_client_talks_to_the_running_program(channel) -> None:
    server = CommandServer(channel, EchoDispatcher())
    assert server.start() is True
    for _ in range(3):
        out = io.StringIO()
        assert client.main(["preset", "select", "Имя"], channel=channel, out=out) == 7
        assert out.getvalue() == "preset|select|Имя\n"
    server.stop()
    server._thread.join(3)
    assert not server._thread.is_alive()


@linux_only
def test_nobody_else_can_open_the_socket(channel) -> None:
    assert channel.open() == ""
    assert (channel._socket_path().stat().st_mode & 0o777) == 0o600


@linux_only
def test_a_caller_with_another_user_id_is_turned_away(channel, monkeypatch) -> None:
    from platforms.linux import command_channel

    server = CommandServer(channel, EchoDispatcher())
    assert server.start()
    monkeypatch.setattr(command_channel, "_peer_uid", lambda _sock: 65534)
    assert client.main(["status"], channel=channel, out=io.StringIO(), err=io.StringIO()) == 1


@linux_only
def test_garbage_gets_an_answer_and_does_not_break_the_server(channel) -> None:
    server = CommandServer(channel, EchoDispatcher())
    assert server.start()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as raw:
        raw.connect(str(channel._socket_path()))
        raw.sendall(struct.pack("<I", 1 << 30))
        assert struct.unpack("<I", raw.recv(4))[0] == EXIT_USAGE
    assert client.main(["ok"], channel=channel, out=io.StringIO()) == 7


@linux_only
def test_no_program_is_told_by_its_own_exit_code(channel) -> None:
    err = io.StringIO()
    assert client.main(["status"], channel=channel, err=err) == EXIT_NOT_RUNNING
    assert "не запущен" in err.getvalue()


def test_a_refused_channel_leaves_the_program_running() -> None:
    from platforms.stub import PLATFORM

    assert CommandServer(PLATFORM.command_channel, EchoDispatcher()).start() is False


def test_the_windows_client_speaks_the_same_protocol() -> None:
    from cli import model, protocol
    from platforms.windows.command_channel import PIPE_ACCESS, PIPE_NAME

    source = (ROOT / "tools" / "zapret_cli" / "zapret_cli.c").read_text(encoding="utf-8")
    pipe = re.search(r'#define PIPE_NAME L"(.+)"', source).group(1).replace("\\\\", "\\")
    assert pipe == PIPE_NAME
    assert f"#define MAX_REQUEST ({protocol.MAX_REQUEST_BYTES // 1024}u * 1024u)" in source
    assert f"#define MAX_REPLY ({protocol.MAX_REPLY_BYTES // 1024 // 1024}u * 1024u * 1024u)" in source
    for name in ("EXIT_FAILED", "EXIT_USAGE", "EXIT_NOT_RUNNING"):
        assert f"#define {name} {getattr(model, name)}\n" in source
    # administrators and the system only; "P" keeps inherited rights out
    assert PIPE_ACCESS == "D:P(A;;GA;;;BA)(A;;GA;;;SY)"


@linux_only
def test_main_becomes_the_client_before_any_window_code(monkeypatch) -> None:
    import runpy

    monkeypatch.setattr(client, "main", lambda args: len(args))
    monkeypatch.setattr(sys, "argv", ["zapretgui", "--cli", "preset", "list"])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(ROOT / "src" / "main.py"), run_name="__main__")
    assert stopped.value.code == 2
