"""Настоящее окружение подбора: winws2, WinDivert, сеть, настройки.

Движок (``engine``) работает только через этот класс, а тесты подставляют
вместо него свою версию без сети и процессов.
"""

from __future__ import annotations

from blockcheck.strategy_search.probe_profile import (
    PROTOCOL_HTTP80,
    PROTOCOL_QUIC,
    PROTOCOL_STUN_VOICE,
    PROTOCOL_UDP_GAMES,
)
import logging
import os
import shlex
import time
from collections.abc import Callable, Sequence

from blockcheck.strategy_search import probes
from blockcheck.strategy_search.engine import STOP_WINWS, ScanFatal
from blockcheck.strategy_search.ordering import Candidate
from blockcheck.strategy_search.winws_session import WinwsSession
from utils.hidden_errors import hidden_error

# Срок одного приветствия при поиске пропускаемых имён: короче обычного, их до трёх десятков.
HELLO_DISCOVERY_TIMEOUT_S = 2.5
# Малое окно: сервер отдаёт ответ по байту, с задержкой подтверждений — 2 байта на медленной линии идут секунды.
WINDOW_PROBE_TIMEOUT_S = 5.0
# Сколько соседних видеосерверов проверять одновременно.
WINDOW_SIBLING_WORKERS = 6

logger = logging.getLogger(__name__)

# Временный конфиг пробы лежит в корне программы, рядом с exe.
PROBE_CONFIG_NAME = "blockcheck_probe.txt"
# Прошлые версии подбора оставляли эти файлы; убираем, если найдутся.
_STALE_PROBE_FILES = (PROBE_CONFIG_NAME, "blockcheck_probe_hosts.txt", "blockcheck_probe_games_ipset.txt")

# При активном Kaspersky частые циклы старт/стоп winws2 провоцируют гонку
# драйверов (WinDivert против kl*.sys) в ядре — даём фильтрам время на разрядку.
KASPERSKY_STRATEGY_COOLDOWN_SECONDS = 2.0


def config_path_value(path: str, root: str) -> str:
    """Путь в виде значения для ``@config``: winws2 разбирает файл через wordexp.

    wordexp съедает обратные слеши и режет значение по пробелу, поэтому сырой
    ``D:\\Programs\\Zapret\\lists\\ipset-all.txt`` winws2 не находит и не стартует.
    winws2 запускается с cwd = корень установки: путь внутри корня пишется
    относительно него прямым слешем (как ``lists/ipset-all.txt`` в пресетах),
    остальные — абсолютными с прямыми слешами; значение берётся в кавычки при необходимости.
    """
    text = str(path or "")
    try:
        rel = os.path.relpath(os.path.abspath(text), os.path.abspath(root))
    except ValueError:
        rel = ""
    if rel and not rel.startswith(".."):
        text = rel
    return shlex.quote(text.replace("\\", "/"))


def strategy_pause_seconds() -> float:
    """Пауза между стратегиями: без Kaspersky не нужна, с ним — обязательна."""
    try:
        from platforms import Cap, current as current_platform

        if not current_platform().has(Cap.ANTIVIRUS_PROBE):
            return 0.0  # no antivirus probe on this system: nothing slows the driver down
        from utils.antivirus_probe import is_kaspersky_present

        if is_kaspersky_present():
            return KASPERSKY_STRATEGY_COOLDOWN_SECONDS
    except Exception as error:
        logger.debug("Kaspersky probe failed, using cooldown: %s", error)
        return KASPERSKY_STRATEGY_COOLDOWN_SECONDS
    return 0.0


class RealEnvironment:
    def __init__(
        self,
        *,
        shutdown_sync: Callable[..., object],
        load_fakes_catalog: Callable[[], object] | None = None,
        log: Callable[[str], None] = lambda _message: None,
    ) -> None:
        from config.runtime_layout import APPLICATION_PATHS
        from utils.socket_cancel import SocketCancel

        self._shutdown_sync = shutdown_sync
        self._load_fakes_catalog = load_fakes_catalog
        self._log = log
        self._root = str(APPLICATION_PATHS.root)
        self._cancel = SocketCancel()
        self._fakes_catalog = None
        self._fakes_error = ""
        self._fakes_loaded = False
        self._games_paths: dict[str, list[str]] = {}
        self._needs_readiness_check = True
        self._pause: float | None = None
        self._winws2 = ""

    # --- Каталог, история, фейки ------------------------------------------------

    def load_candidates(self, scan_protocol: str) -> list[Candidate]:
        from config.runtime_layout import APPLICATION_PATHS
        from core.paths import AppPaths
        from profile.strategy_catalog import load_strategy_catalogs_with_signature
        from profile.strategy_usage import load_builtin_strategy_usage
        from settings.mode import ENGINE_WINWS2

        catalog_name = {
            PROTOCOL_STUN_VOICE: "voice",
            PROTOCOL_UDP_GAMES: "udp",
            PROTOCOL_HTTP80: "http80",
            PROTOCOL_QUIC: "udp",
        }.get(scan_protocol, "tcp")
        app_paths = AppPaths(user_root=APPLICATION_PATHS.user_data_root, local_root=APPLICATION_PATHS.root)
        signature, catalogs = load_strategy_catalogs_with_signature(app_paths, ENGINE_WINWS2)
        entries = catalogs.get(catalog_name, {})
        try:
            # Как часто стратегия стоит в готовых пресетах — подсказка порядку, не фильтр.
            usage = load_builtin_strategy_usage(app_paths, ENGINE_WINWS2, catalogs, signature).services
        except Exception:
            hidden_error()
            logger.debug("strategy usage for search order failed", exc_info=True)
            usage = {}
        return [
            Candidate(
                strategy_id,
                getattr(entry, "name", "") or strategy_id,
                getattr(entry, "args", "") or "",
                label=str(getattr(entry, "label", "") or ""),
                usage=int(usage.get((catalog_name, strategy_id), 0)),
            )
            for strategy_id, entry in entries.items()
        ]

    def load_history(self, key: str):
        from blockcheck.strategy_search.history import load_target_history

        return load_target_history(key, now=time.time())

    def record_history(self, key: str, *, confirmed: list[str], failed: list[str]) -> None:
        from blockcheck.strategy_search.history import record_results

        record_results(key, confirmed=confirmed, failed=failed, now=time.time())

    def blob_lines(self, strategy_args: str) -> list[str]:
        """Строки ``--blob=`` для фейков стратегии: реестр читается один раз."""
        from profile.preset_blob_declarations import plan_blob_declaration_lines

        if not self._fakes_loaded:
            self._fakes_loaded = True
            if self._load_fakes_catalog is None:
                self._fakes_error = "реестр фейков не подключён"
            else:
                try:
                    self._fakes_catalog = self._load_fakes_catalog()
                except Exception as error:
                    self._fakes_error = str(error) or type(error).__name__
                    self._log(f"Реестр фейков недоступен: {self._fakes_error}")

        def _catalog():
            if self._fakes_catalog is None:
                raise RuntimeError(self._fakes_error or "реестр фейков недоступен")
            return self._fakes_catalog

        lines, report = plan_blob_declaration_lines(str(strategy_args or "").split("\n"), {}, _catalog)
        if report.unknown and not report.catalog_error:
            self._log(f"  фейки без объявления: {', '.join(report.unknown)}")
        return lines

    def games_ipset_paths(self, udp_games_scope: str) -> list[str]:
        from blockcheck.strategy_scan_targeting import resolve_games_ipset_paths

        if udp_games_scope not in self._games_paths:
            self._games_paths[udp_games_scope] = [
                config_path_value(path, self._root) for path in resolve_games_ipset_paths(udp_games_scope)
            ]
        return self._games_paths[udp_games_scope]

    # --- Запуск и чистка ----------------------------------------------------------

    def pre_cleanup(self) -> None:
        """Остановить Zapret и почистить WinDivert, чтобы ничего не мешало замерам."""
        from winws_runtime.runtime.scan_guard import mark_external_winws_scan_active

        # Подбор сам запускает и гасит winws2: окно программы не должно
        # считать это падением Zapret и перезапускать его.
        mark_external_winws_scan_active(True)
        self._remove_probe_files()
        result = self._shutdown_sync(reason="blockcheck_pre_scan", include_cleanup=True)
        if getattr(result, "still_running", False):
            raise ScanFatal("Не удалось остановить Zapret перед подбором. Остановите его вручную и повторите.", STOP_WINWS)
        self._needs_readiness_check = True

    def post_cleanup(self) -> None:
        from winws_runtime.runtime.scan_guard import mark_external_winws_scan_active

        try:
            self._shutdown_sync(reason="blockcheck_post_scan", include_cleanup=True)
        except Exception:
            logger.exception("post-scan shutdown failed")
        finally:
            self._remove_probe_files()
            mark_external_winws_scan_active(False)

    def _probe_folder(self) -> str:
        """The writable folder of the temporary probe config of a helper-run engine (created on demand)."""
        from config.runtime_layout import APPLICATION_PATHS

        folder = str(APPLICATION_PATHS.tmp_dir)
        os.makedirs(folder, exist_ok=True)
        return folder

    def _remove_probe_files(self) -> None:
        from config.runtime_layout import APPLICATION_PATHS

        for folder in {self._root, str(APPLICATION_PATHS.tmp_dir)}:
            for name in _STALE_PROBE_FILES:
                path = os.path.join(folder, name)
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except OSError:
                    pass

    def _winws2_path(self) -> str:
        if not self._winws2:
            from settings.mode import EXE_NAME_WINWS2, ZAPRET2_MODE, exe_path_for_launch_method

            path = exe_path_for_launch_method(ZAPRET2_MODE)
            if not os.path.exists(path):
                raise ScanFatal(f"Не найден {EXE_NAME_WINWS2}: {path}. Переустановите программу.", STOP_WINWS)
            self._winws2 = path
        return self._winws2

    def start_session(self, config_text: str) -> WinwsSession:
        from platforms import Cap, current as current_platform

        if not current_platform().has(Cap.DIRECT_ENGINE_PROCESS):
            return self._start_helper_session(config_text)
        from winws_runtime.runtime.scan_guard import mark_external_winws_scan_active

        # Флаг «идёт подбор» живёт ограниченное время; полный подбор бывает
        # дольше, поэтому каждая стратегия продлевает его.
        mark_external_winws_scan_active(True)
        exe = self._winws2_path()
        if self._needs_readiness_check:
            self._ensure_windivert_ready()
            self._needs_readiness_check = False
        # Конфиг со своим содержимым — правка пресета здесь невозможна: это
        # временный @config пробы (preset_contract.GENERATED_CONFIG_EXEMPTIONS).
        path = os.path.join(self._root, PROBE_CONFIG_NAME)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(config_text)
        return _ManagedSession(
            WinwsSession([exe, f"@{path}"], cwd=self._root, cancelled=lambda: self._cancel.cancelled),
            self,
        )

    def _start_helper_session(self, config_text: str):
        """Системы, где движок запускает служба-помощник (Linux): временный @config пробы, запуск через запускатель."""
        from blockcheck.strategy_search.helper_session import HelperSession
        from platforms import current as current_platform

        # Not the program folder: on Linux it is /opt/zapretgui, read-only for the person ("Permission denied" in BlockCheck).
        # Here the app itself reads the file and sends the arguments to the helper, so any writable folder will do.
        path = os.path.join(self._probe_folder(), PROBE_CONFIG_NAME)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(config_text)

        def _runner():
            engine = current_platform().engine
            return engine.current_runner() or engine.runner("")

        return _ManagedSession(HelperSession(path, runner_getter=_runner, cancelled=lambda: self._cancel.cancelled), self)

    def _on_stop_failed(self) -> None:
        self._log("  winws2 не завершился — принудительная остановка")
        try:
            self._shutdown_sync(reason="blockcheck_kill_failed", include_cleanup=True)
        except Exception:
            hidden_error()
            logger.debug("forced shutdown after failed stop", exc_info=True)
        self._needs_readiness_check = True

    def recover_after_crash(self) -> None:
        from platforms import Cap, current as current_platform

        if current_platform().has(Cap.DIRECT_ENGINE_PROCESS):
            from winws_runtime.runtime.system_ops import stop_own_winws_processes_runtime

            try:
                stop_own_winws_processes_runtime()
            except Exception:
                hidden_error()
                logger.debug("winws stop after crash failed", exc_info=True)
        else:
            # Движок ведёт служба-помощник: остановка снимает и его процесс, и правила перехвата.
            runner = current_platform().engine.current_runner()
            try:
                if runner is not None:
                    runner.stop()
            except Exception:
                hidden_error()
                logger.debug("engine stop after crash failed", exc_info=True)
        # Пауза нужна только при Kaspersky: это не ожидание готовности, а
        # разрядка между запусками, чтобы фильтры антивируса успели отработать.
        pause = self.strategy_pause_seconds()
        if pause > 0:
            self._cancel.sleep(pause)
        self._needs_readiness_check = True

    def _ensure_windivert_ready(self) -> None:
        """Служба драйвера не застряла? Если застряла — подбор невозможен."""
        from winws_runtime.health.windivert_diagnostics import ensure_windivert_ready_before_spawn
        from winws_runtime.runtime.system_ops import recover_windivert_runtime

        try:
            result = ensure_windivert_ready_before_spawn()
        except Exception:
            hidden_error()
            logger.debug("WinDivert driver service check failed", exc_info=True)
            return
        if result.ready:
            return
        self._log(f"  Служба драйвера WinDivert не готова ({result.blocker}), восстанавливаю...")
        try:
            recover_windivert_runtime()
            result = ensure_windivert_ready_before_spawn()
        except Exception:
            hidden_error()
            logger.debug("WinDivert recovery failed", exc_info=True)
        if result.ready:
            self._log("  Служба драйвера WinDivert готова после восстановления")
            return
        # Пока служба застряла, не запустится ни одна стратегия.
        raise ScanFatal(result.description, STOP_WINWS)

    def strategy_pause_seconds(self) -> float:
        if self._pause is None:
            self._pause = strategy_pause_seconds()
        return self._pause

    # --- Сеть -------------------------------------------------------------------------

    def control_alive(self) -> bool:
        return probes.control_alive(cancel=self._cancel)

    def resolve(self, host: str, port: int, *, udp: bool) -> tuple[list[str], str]:
        return probes.resolve_target_addresses(host, port, udp=udp)

    def probe_https(self, host: str, addresses: Sequence[str]):
        return probes.probe_https_addresses(host, addresses, cancel=self._cancel)

    def probe_quic(self, host: str, addresses: Sequence[str]):
        return probes.probe_quic_addresses(host, addresses, cancel=self._cancel)

    def quic_blocked_by_name(self, host: str, address: str) -> bool:
        return probes.quic_blocked_by_name(host, address, cancel=self._cancel)

    def probe_http(self, host: str, addresses: Sequence[str]):
        return probes.probe_http_addresses(host, addresses, cancel=self._cancel)

    def probe_volume(self, host: str, address: str, answered):
        return probes.probe_volume(host, address, answered, cancel=self._cancel)

    def probe_hello(self, address: str, name: str | None) -> bool | None:
        """Начало шифрования к адресу с именем ``name``: True — прошло, False — оборвали, None — нет соединения."""
        from diagnostics.block_cause import HELLO_CANCELLED, HELLO_CONNECT, tls_hello

        result = tls_hello(address, name, timeout=HELLO_DISCOVERY_TIMEOUT_S, cancel=self._cancel)
        if result.kind in (HELLO_CONNECT, HELLO_CANCELLED):
            return None
        return bool(result.answered)

    def probe_window(self, address: str) -> bool | None:
        """TLS с адреса режут по ответу сервера? True — окно в 1 байт ответило дважды, а окно в 1 КБ — нет.

        None — нет соединения или «Стоп». Та же проба, что у BlockCheck (``block_cause.window_facts``).
        """
        from diagnostics.block_cause import HELLO_CANCELLED, HELLO_CONNECT, reply_window_proven, window_facts

        small, control = window_facts(address, self._cancel, timeout=WINDOW_PROBE_TIMEOUT_S)
        if small.kind in (HELLO_CONNECT, HELLO_CANCELLED) or (control is not None and control.kind == HELLO_CANCELLED):
            return None
        return reply_window_proven(small, control)

    def server_window(self, address: str) -> int | None:
        """Окно приёма сервера сразу после соединения (``platforms.current().netprobe``). None — не узнать."""
        from platforms import current as current_platform

        return current_platform().netprobe.tcp_server_window(address, timeout=HELLO_DISCOVERY_TIMEOUT_S)

    def video_siblings(self, host: str) -> list[str]:
        """Адреса соседних видеосерверов того же узла (rr1…rr20 того же sn-…): YouTube раздаёт видео со всех них."""
        from blockcheck.strategy_search.probes import sibling_video_hosts

        found: list[str] = []
        for name in sibling_video_hosts(host):
            addresses, error = self.resolve(name, 443, udp=False)
            found.extend(address for address in addresses if not error and address not in found)
        return found

    def site_addresses(self, host: str) -> list[str]:
        """Адреса имени по ответам эталонных DNS-серверов (шифрованным запросом): у CDN их обычно несколько."""
        from utils.dns_reference import reference_addresses

        if self._cancel.cancelled:
            return []
        return reference_addresses(host)

    def reply_window_among(self, addresses) -> list[str]:
        """Из ``addresses`` — те, где TLS режут по ответу сервера: постороннее имя оборвано, малое окно доказано.

        Параллельно, но с шагом между стартами: залп соединений к соседним адресам сам бывает поводом
        для фильтра придержать их все.
        """
        from concurrent.futures import ThreadPoolExecutor

        from diagnostics.block_cause import STAGGER_S, later
        from blockcheck.strategy_search.sni_discovery import NEUTRAL_NAME

        def one(address: str) -> str:
            if self.probe_hello(address, NEUTRAL_NAME) is not False:
                return ""
            return address if self.probe_window(address) else ""

        with ThreadPoolExecutor(max_workers=WINDOW_SIBLING_WORKERS) as pool:
            futures = [
                pool.submit(later, index * STAGGER_S, self._cancel, one, address)
                for index, address in enumerate(addresses)
            ]
            return [address for address in (future.result() for future in futures) if address]

    def probe_udp(self, specs):
        return probes.probe_udp_pool(specs)

    def tcp_port_open(self, address: str, port: int) -> bool:
        return probes.tcp_port_open(address, port)

    def cancel_probes(self) -> None:
        self._cancel.cancel()

    # --- Время ---------------------------------------------------------------------------

    def monotonic(self) -> float:
        return time.monotonic()

    def wall_time(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        # «Стоп» обрывает паузу сразу: ожидание сети и пауза при Kaspersky не держат подбор.
        self._cancel.sleep(seconds)


class _ManagedSession:
    """Сессия, которая при неудачной остановке зовёт полную остановку программы."""

    def __init__(self, session: WinwsSession, env: RealEnvironment) -> None:
        self._session = session
        self._env = env

    def start(self):
        return self._session.start()

    def alive(self) -> bool:
        return self._session.alive()

    def output_tail(self, lines: int = 6) -> str:
        return self._session.output_tail(lines)

    def stop(self) -> bool:
        stopped = self._session.stop()
        if not stopped:
            self._env._on_stop_failed()
        return stopped
