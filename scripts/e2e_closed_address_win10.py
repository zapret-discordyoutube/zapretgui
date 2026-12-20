r"""E2E on a real Windows machine: a site address closed like a provider's IP ban gets a working one in hosts, and the
line goes away when the address answers again (orchestra.address_guard + orchestra.fallback_watch, owner 2026-12-20).

No mocks: the real Windows TCP table, the real DNS cache, real layered probes, the real hosts file. The ban is made
like a provider makes it — packets to one address vanish without an answer or a refusal: a /32 route through a
neighbour with a fake MAC (the Windows firewall does not do: it refuses at once, or lets the replies of an outgoing
connection in).

Run on win10 as administrator from the build tree (CT 201):
    scp scripts/e2e_closed_address_win10.py win10:C:/Users/privacy/AppData/Local/Temp/
    echo '& "C:\Program Files\Python312\python.exe" -I "$env:TEMP\e2e_closed_address_win10.py"' | /root/bin/winps.sh
Exit code 0 — passed; the last line says what failed otherwise. Proven 2026-12-20: ru.wikipedia.org 208.80.153.224
closed → 208.80.153.225 written 28 s later, curl through it 301, line dropped after the ban was lifted.
"""

import os
import subprocess
import sys
import time

SRC = os.environ.get("ZG_SRC", r"C:\ZapretBuild\zapretgui\public_zapretgui\src")
HOST = os.environ.get("ZG_E2E_HOST", "ru.wikipedia.org")
FAKE_HOP = os.environ.get("ZG_E2E_HOP", "10.10.10.249")
sys.path.insert(0, SRC)


def ps(command: str) -> str:
    return subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True).stdout.strip()


def main() -> int:
    import log.log as log_module

    lines: list[str] = []

    def keep(message, level="INFO", *args, **kwargs):
        lines.append(f"{time.strftime('%H:%M:%S')} [{level}] {message}")

    log_module.log = keep
    import orchestra.address_guard as guard
    import orchestra.fallback_watch as watch
    from hosts.address_fallback_block import drop_names, entries
    from hosts.hosts import safe_read_hosts_file

    guard.log = watch.log = keep
    seen_events: list[dict] = []
    original_on_event = guard.AddressGuard.on_event

    def on_event(self, event):
        seen_events.append(dict(event))
        keep(f"event {event.get('ev')} {event.get('ip')} host={event.get('host')!r} app={event.get('app')!r}")
        return original_on_event(self, event)

    guard.AddressGuard.on_event = on_event
    ip = ps(f"(Resolve-DnsName {HOST} -Type A | Where-Object IPAddress | Select -First 1).IPAddress")
    index = ps("(Get-NetRoute -DestinationPrefix 0.0.0.0/0 | Sort RouteMetric | Select -First 1).InterfaceIndex")
    if not ip or not index:
        print("FAIL: no address or no default route")
        return 2
    print("closing", HOST, ip)
    ps(f"New-NetNeighbor -IPAddress {FAKE_HOP} -LinkLayerAddress 02-00-5e-00-00-99 -InterfaceIndex {index} -State Permanent "
       f"-PolicyStore ActiveStore | Out-Null; New-NetRoute -DestinationPrefix {ip}/32 -InterfaceIndex {index} -NextHop {FAKE_HOP} "
       "-PolicyStore ActiveStore | Out-Null")
    alive = {"on": True}
    failure = ""
    try:
        guard.start(alive=lambda: alive["on"], launch_method=lambda: "zapret2_mode")
        # through the Windows resolver, as a program does: the DNS cache names the site for the closed address (a
        # connection without a name from a program that is not a browser is left alone by design)
        blocked = subprocess.run(["curl.exe", "-4", "-s", "-o", "NUL", "-m", "25", "-w", "%{http_code} %{remote_ip}",
                                  f"https://{HOST}"], capture_output=True, text=True).stdout
        blocked = blocked.split()[0] if blocked.split() else ""
        print("curl while closed:", blocked)
        if blocked != "000":
            failure = f"the ban did not hold (curl answered {blocked})"
        rows = {}
        for _ in range(90):
            rows = entries(safe_read_hosts_file() or "")
            if HOST in rows:
                break
            time.sleep(2)
        if not failure and HOST not in rows:
            failure = f"no «Запасные адреса» line within 205 s (events seen: {len(seen_events)})"
        elif not failure and rows[HOST][0] == ip:
            failure = "the line points to the closed address itself"
        if not failure:
            through = ps(f"Clear-DnsClientCache; curl.exe -4 -s -o NUL -m 20 -w '%{{http_code}}' https://{HOST}")
            print("curl through the line:", rows[HOST][0], through)
            if through in ("", "000"):
                failure = f"the site does not open through {rows[HOST][0]}"
    finally:
        alive["on"] = False
        ps(f"Remove-NetRoute -DestinationPrefix {ip}/32 -Confirm:$false; Remove-NetNeighbor -IPAddress {FAKE_HOP} "
           f"-InterfaceIndex {index} -Confirm:$false")
    report = watch.check(redirected=frozenset())
    print("watch after the ban was lifted: dropped", report.dropped, "kept", report.kept)
    if not failure and HOST not in report.dropped:
        failure = "the watch kept the line although the address answers again"
    if HOST in entries(safe_read_hosts_file() or ""):
        drop_names([HOST])  # leave the machine clean whatever happened
    for line in lines[-8:]:
        print(line.encode("ascii", "backslashreplace").decode())
    print("PASSED" if not failure else "FAIL: " + failure)
    return 0 if not failure else 1


if __name__ == "__main__":
    sys.exit(main())
