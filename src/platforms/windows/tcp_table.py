"""IPv4 TCP connection table and closing one connection (iphlpapi): for winws_runtime.runtime.stale_connections."""

from __future__ import annotations

import ctypes
import struct

__all__ = ["delete_tcp_entry", "ipv4_tcp_table", "tcp_connections"]

_AF_INET = 2
_AF_INET6 = 23
_TCP_TABLE_OWNER_PID_ALL = 5
_MIB_TCP_STATE_DELETE_TCB = 12


class _Row(ctypes.Structure):
    _fields_ = [
        ("dwState", ctypes.c_uint32),
        ("dwLocalAddr", ctypes.c_uint32),
        ("dwLocalPort", ctypes.c_uint32),
        ("dwRemoteAddr", ctypes.c_uint32),
        ("dwRemotePort", ctypes.c_uint32),
    ]


def ipv4_tcp_table() -> list[tuple[int, int, int, int, int, int]]:
    """(state, local addr, local port, remote addr, remote port, pid) of IPv4 TCP connections."""
    iphlpapi = ctypes.windll.iphlpapi
    size = ctypes.c_uint32(0)
    iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, _AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
    buffer = ctypes.create_string_buffer(size.value + 4096)
    size = ctypes.c_uint32(len(buffer))
    if iphlpapi.GetExtendedTcpTable(buffer, ctypes.byref(size), False, _AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0) != 0:
        return []
    raw = buffer.raw
    count = struct.unpack_from("<I", raw, 0)[0]
    return [struct.unpack_from("<IIIIII", raw, 4 + index * 24) for index in range(count)]


def _raw_table(family: int) -> bytes:
    iphlpapi = ctypes.windll.iphlpapi
    size = ctypes.c_uint32(0)
    iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, family, _TCP_TABLE_OWNER_PID_ALL, 0)
    buffer = ctypes.create_string_buffer(size.value + 4096)
    size = ctypes.c_uint32(len(buffer))
    if iphlpapi.GetExtendedTcpTable(buffer, ctypes.byref(size), False, family, _TCP_TABLE_OWNER_PID_ALL, 0) != 0:
        return b""
    return buffer.raw


def tcp_connections() -> list[tuple[int, str, int, int, int]]:
    """(state, remote address, remote port, local port, pid) of IPv4 and IPv6 TCP connections (read only)."""
    import socket

    rows: list[tuple[int, str, int, int, int]] = []
    for state, _laddr, lport, raddr, rport, pid in ipv4_tcp_table():
        rows.append((state, socket.inet_ntoa(struct.pack("<I", raddr)), socket.ntohs(rport & 0xFFFF), socket.ntohs(lport & 0xFFFF), pid))
    raw = _raw_table(_AF_INET6)
    if raw:
        count = struct.unpack_from("<I", raw, 0)[0]
        for index in range(count):
            # MIB_TCP6ROW_OWNER_PID: local addr, scope, port; remote addr, scope, port; state; pid
            _laddr, _lscope, lport, raddr, _rscope, rport, state, pid = struct.unpack_from("<16sII16sIIII", raw, 4 + index * 56)
            rows.append((state, socket.inet_ntop(socket.AF_INET6, raddr), socket.ntohs(rport & 0xFFFF), socket.ntohs(lport & 0xFFFF), pid))
    return rows


def delete_tcp_entry(row) -> bool:
    """Close one IPv4 connection (SetTcpEntry DELETE_TCB, needs administrator rights)."""
    entry = _Row(_MIB_TCP_STATE_DELETE_TCB, row[1], row[2], row[3], row[4])
    return ctypes.windll.iphlpapi.SetTcpEntry(ctypes.byref(entry)) == 0
