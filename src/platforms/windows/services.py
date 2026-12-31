from __future__ import annotations

import time

ERROR_SERVICE_DOES_NOT_EXIST = 1060


def _start_type(name: str) -> int:
    """From the registry: QueryServiceConfig answers 1734 or 1783 for a command line of 4000 characters and more, and the
    services of other bypasses have exactly such ones (win10, 01.01.2027)."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{name}") as key:
            return int(winreg.QueryValueEx(key, "Start")[0])
    except (OSError, ValueError):
        return 0


class WindowsServices:
    """Windows services through pywin32. It is imported inside the methods: loading it
    at start would slow the launch gate and could fail before any error window can show."""

    def is_running(self, name: str) -> bool:
        import win32service

        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            try:
                svc = win32service.OpenService(scm, name, win32service.SERVICE_QUERY_STATUS)
            except win32service.error as exc:
                if exc.winerror == ERROR_SERVICE_DOES_NOT_EXIST:
                    return False
                raise  # other errors go up to the caller
            try:
                return win32service.QueryServiceStatus(svc)[1] == win32service.SERVICE_RUNNING
            finally:
                win32service.CloseServiceHandle(svc)
        finally:
            win32service.CloseServiceHandle(scm)

    def start(self, name: str, timeout: float = 10) -> bool:
        try:
            import win32serviceutil

            win32serviceutil.StartService(name)

            started = time.time()
            while time.time() - started < timeout:
                if self.is_running(name):
                    return True
                time.sleep(0.5)
            return False
        except Exception as exc:
            # The service was already running.
            return "уже запущена" in str(exc) or "already running" in str(exc).lower()

    def of_processes(self, pids) -> dict[int, tuple[str, bool]]:
        """pid -> (service name, starts with Windows). A process of no service is not in the answer."""
        import win32service

        wanted = {int(pid) for pid in pids}
        found: dict[int, tuple[str, bool]] = {}
        if not wanted:
            return found
        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT | win32service.SC_MANAGER_ENUMERATE_SERVICE)
        try:
            for row in win32service.EnumServicesStatusEx(scm, win32service.SERVICE_WIN32, win32service.SERVICE_ACTIVE):
                pid = int(row.get("ProcessId") or 0)
                if pid not in wanted:
                    continue
                name = str(row["ServiceName"])
                found[pid] = (name, _start_type(name) == win32service.SERVICE_AUTO_START)
        finally:
            win32service.CloseServiceHandle(scm)
        return found

    def stop_autostart(self, name: str) -> bool:
        import win32service

        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            svc = win32service.OpenService(scm, name, win32service.SERVICE_CHANGE_CONFIG)
            try:
                same = win32service.SERVICE_NO_CHANGE
                win32service.ChangeServiceConfig(svc, same, win32service.SERVICE_DEMAND_START, same, None, None, 0, None, None, None, None)
                return True
            finally:
                win32service.CloseServiceHandle(svc)
        finally:
            win32service.CloseServiceHandle(scm)
