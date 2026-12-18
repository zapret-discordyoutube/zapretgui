"""Names in the Windows DNS cache that point to an address (dnsapi, read only): for orchestra.unanswered_watch.

DnsGetCacheDataTable lists the cached names; DnsQuery_W with DNS_QUERY_NO_WIRE_QUERY reads one name from the cache
without asking the network. A name whose cached A or AAAA records hold the address is returned.
"""

from __future__ import annotations

import ctypes
import socket
import struct
from ctypes import wintypes

__all__ = ["names_for_address"]

_DNS_TYPE_A = 1
_DNS_TYPE_AAAA = 28
_DNS_QUERY_NO_WIRE_QUERY = 0x10
_DNS_FREE_RECORD_LIST = 1


class _CacheEntry(ctypes.Structure):
    pass


_CacheEntry._fields_ = [
    ("pNext", ctypes.POINTER(_CacheEntry)),
    ("pszName", wintypes.LPWSTR),
    ("wType", wintypes.WORD),
    ("wDataLength", wintypes.WORD),
    ("dwFlags", wintypes.DWORD),
]


class _Record(ctypes.Structure):
    pass


_Record._fields_ = [
    ("pNext", ctypes.POINTER(_Record)),
    ("pName", wintypes.LPWSTR),
    ("wType", wintypes.WORD),
    ("wDataLength", wintypes.WORD),
    ("Flags", wintypes.DWORD),
    ("dwTtl", wintypes.DWORD),
    ("dwReserved", wintypes.DWORD),
    ("Data", ctypes.c_ubyte * 16),
]


def _cached_addresses(dnsapi, name: str, record_type: int) -> list[str]:
    result = ctypes.POINTER(_Record)()
    if dnsapi.DnsQuery_W(name, record_type, _DNS_QUERY_NO_WIRE_QUERY, None, ctypes.byref(result), None) != 0:
        return []
    found: list[str] = []
    try:
        record = result
        while record:
            item = record.contents
            data = bytes(item.Data)
            if item.wType == _DNS_TYPE_A:
                found.append(socket.inet_ntoa(data[:4]))
            elif item.wType == _DNS_TYPE_AAAA:
                found.append(socket.inet_ntop(socket.AF_INET6, data[:16]))
            record = item.pNext
    finally:
        dnsapi.DnsRecordListFree(result, _DNS_FREE_RECORD_LIST)
    return found


def names_for_address(address: str) -> list[str]:
    """Cached names that resolve to the address, as Windows keeps them now."""
    dnsapi = ctypes.windll.dnsapi
    dnsapi.DnsQuery_W.argtypes = [wintypes.LPCWSTR, wintypes.WORD, wintypes.DWORD, ctypes.c_void_p,
                                  ctypes.POINTER(ctypes.POINTER(_Record)), ctypes.c_void_p]
    dnsapi.DnsRecordListFree.argtypes = [ctypes.POINTER(_Record), ctypes.c_int]
    record_type = _DNS_TYPE_AAAA if ":" in address else _DNS_TYPE_A
    key = address.strip().casefold()
    head = ctypes.POINTER(_CacheEntry)()
    if not dnsapi.DnsGetCacheDataTable(ctypes.byref(head)):
        return []
    names: list[str] = []
    entry = head
    while entry:
        item = entry.contents
        name = str(item.pszName or "")
        if name and item.wType == record_type and name.casefold() not in {n.casefold() for n in names}:
            if any(found.casefold() == key for found in _cached_addresses(dnsapi, name, record_type)):
                names.append(name)
        entry = item.pNext
    return names
