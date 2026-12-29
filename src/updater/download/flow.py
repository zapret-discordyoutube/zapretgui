from __future__ import annotations

"""Путь установки обновления целиком — без Qt и без окон.

1. Узнать выпуск и собрать источники (Forgejo или зеркало, плюс зеркала).
2. Скачать и проверить установщик прямо в закрытый каталог состояния.
3. Если сеть не пустила, а DPI работает, — один повтор с остановленным DPI.
4. Остановить DPI (установщик заменяет его файлы) и передать установку
   наблюдателю.

Если установщик так и не запустился, DPI запускается обратно в ``finally`` —
при любой ошибке и при отмене. Страница больше ничем из этого не владеет.
"""

import os
import tempfile
from collections.abc import Callable
from pathlib import Path

from config.build_info import APP_VERSION, CHANNEL
from log.log import log

from ..dpi_guard import DpiGuard
from ..install import paths
from ..install.launcher import (
    InstallerHandoff,
    ensure_private_state_dir,
    stage_installer,
    start_supervised_installation,
)
from ..install.splash import RestartSplashSpec, show_restart_splash
from ..release import outcome
from ..release.resolver import lookup_latest_release
from ..release_contract import ReleaseArtifactMetadata
from ..versions import compare_versions, normalize_version
from zapret_update.manifest import ManifestError

from ..install import file_update
from ..release.signed import fetch_signed_release
from .contracts import HandoffError, ReleaseLookupError, UpdateNotNeeded, UpdateSignatureError, write_error_text
from .downloader import (
    CancellationToken,
    LocalWriteError,
    UpdateArtifact,
    UpdateCancelled,
    UpdatePipelineError,
    build_download_sources,
    download_artifact,
)


UPDATE_LOG_LEVEL = "🔁 UPDATE"
PART_SUFFIX = ".part"


def resolve_artifact(*, requested_version: str = "", allow_same_version: bool = False) -> UpdateArtifact:
    """Выпуск для установки: версия, размер, SHA-256 и источники одного ответа.

    ``allow_same_version`` нужен починке: там ставится ровно установленная
    версия, а не более новая.
    """
    lookup = lookup_latest_release(CHANNEL)
    if not lookup.ok:
        raise ReleaseLookupError(lookup.error or "Не удалось получить данные выпуска")

    metadata = ReleaseArtifactMetadata.from_mapping(lookup.release or {})
    remote_version = normalize_version(metadata.version)
    gap = compare_versions(APP_VERSION, remote_version)
    if gap > 0 or (gap == 0 and not allow_same_version):
        raise UpdateNotNeeded(f"Обновление v{remote_version} уже не требуется")
    if requested_version and compare_versions(remote_version, requested_version) < 0:
        raise ReleaseLookupError("Сервер вернул более старый выпуск")

    # Что именно качать, говорит только подписанный список выпуска: сумма и
    # размер от источника лишь сверяются с ним.
    try:
        signed = fetch_signed_release(
            lookup.release or {},
            channel=CHANNEL,
            current_version=APP_VERSION,
            allow_same=allow_same_version,
        )
    except ManifestError as exc:
        # сеть — не подпись: «не прошёл проверку подписи» читалось как подмена выпуска, а список просто не скачался
        said = "не скачался" if exc.code == "nosig" else "не прошёл проверку подписи"
        raise UpdateSignatureError(f"Выпуск v{remote_version} {said}: {exc}", exc.code) from None
    manifest = signed.manifest
    installer = manifest.installer
    if installer.sha256 != metadata.sha256 or installer.size != metadata.file_size:
        raise UpdateSignatureError(
            f"Источник описал установщик v{remote_version} иначе, чем подписанный список выпуска", "sign"
        )
    log(f"Выпуск v{remote_version} подтверждён подписью (ключ {manifest.key})", UPDATE_LOG_LEVEL)

    return UpdateArtifact(
        version=remote_version,
        file_name=metadata.file_name,
        expected_size=installer.size,
        expected_sha256=installer.sha256,
        sources=build_download_sources(metadata),
        signed=signed,
    )


def _remove_leftovers(state_dir: Path) -> None:
    """Убирает недокачанные файлы прошлых попыток."""
    for pattern in (f"{paths.CACHED_INSTALLER_NAME}.*{PART_SUFFIX}", f"{paths.CACHED_INSTALLER_NAME}.*.tmp"):
        for leftover in state_dir.glob(pattern):
            try:
                leftover.unlink()
            except OSError:
                pass


def download_and_stage(
    artifact: UpdateArtifact,
    *,
    token: CancellationToken,
    on_progress: Callable[[int, int, int], None] | None = None,
) -> InstallerHandoff:
    """Скачивает и проверяет установщик и кладёт его на постоянное место."""
    ensure_private_state_dir()
    state_dir = paths.update_state_dir()
    _remove_leftovers(state_dir)
    try:
        descriptor, part_name = tempfile.mkstemp(
            prefix=f"{paths.CACHED_INSTALLER_NAME}.", suffix=PART_SUFFIX, dir=str(state_dir)
        )
        os.close(descriptor)
    except OSError as exc:
        raise LocalWriteError(write_error_text("Не удалось создать файл обновления", exc, state_dir)) from exc

    part_path = Path(part_name)
    try:
        download_artifact(artifact, part_path, token=token, on_progress=on_progress)
        token.checkpoint()
        try:
            return stage_installer(
                part_path,
                version=artifact.version,
                sha256=artifact.expected_sha256,
                size=artifact.expected_size,
                checkpoint=token.checkpoint,
                move=True,
            )
        except PermissionError as exc:
            raise LocalWriteError(
                "Сохранённый установщик занят другой программой (антивирус или прошлая установка)"
            ) from exc
        except OSError as exc:
            raise LocalWriteError(write_error_text("Не удалось сохранить установщик", exc, state_dir)) from exc
    finally:
        try:
            part_path.unlink(missing_ok=True)
        except OSError:
            pass


def _note_setup_path(handoff) -> None:
    """Путь «установщиком» и его размер — для отчёта серверу; установке не мешает никогда."""
    try:
        size = Path(str(handoff.installer_path)).stat().st_size
        outcome.note_path(str(handoff.version or ""), outcome.VIA_SETUP, size)
    except Exception as exc:  # noqa: BLE001 — сведения для статистики, не для установки
        log(f"Путь обновления не записан: {exc}", "🔁 UPDATE")


def _resolve_and_download(
    requested_version: str,
    *,
    token: CancellationToken,
    on_stage: Callable[[str], None],
    on_progress: Callable[[int, int, int], None] | None,
    artifact: UpdateArtifact | None = None,
) -> InstallerHandoff:
    if artifact is None:
        on_stage("Проверка выпуска…")
        artifact = resolve_artifact(requested_version=requested_version)
    token.checkpoint()
    on_stage("Скачивание обновления…")
    return download_and_stage(artifact, token=token, on_progress=on_progress)


def _installs_system_packages() -> bool:
    """Не Windows: программа себя не заменяет, а отдаёт пакет менеджеру пакетов системы."""
    from platforms import current

    return current().updates.platform_key != "windows"


def _run_package_install(
    requested_version: str,
    *,
    token: CancellationToken,
    on_stage: Callable[[str], None],
    on_progress: Callable[[int, int, int], None] | None,
) -> None:
    """Обновление в Linux: найти выпуск, скачать пакет, сверить сумму и поставить его через менеджер пакетов.

    Подписанного списка выпуска здесь нет (он описывает установщик Windows): пакет проверяется по SHA-256 из ответа
    источника, как и при установке из уведомления. Тот же путь, что у кнопки «Скачать и установить» в уведомлении.
    """
    from ..package_update import download_and_install

    on_stage("Проверка выпуска…")
    lookup = lookup_latest_release(CHANNEL)
    if not lookup.ok:
        raise ReleaseLookupError(lookup.error or "Не удалось получить данные выпуска")
    release = lookup.release or {}
    remote_version = normalize_version(ReleaseArtifactMetadata.from_mapping(release).version)
    if compare_versions(APP_VERSION, remote_version) >= 0:
        raise UpdateNotNeeded(f"Обновление v{remote_version} уже не требуется")
    if requested_version and compare_versions(remote_version, requested_version) < 0:
        raise ReleaseLookupError("Сервер вернул более старый выпуск")
    token.checkpoint()
    on_stage("Скачивание пакета…")

    def progress(received: int, total: int) -> None:
        if on_progress is not None and total > 0:
            on_progress(int(received * 100 / total), int(received), int(total))
        if total > 0 and received >= total:
            on_stage("Установка пакета: система спросит пароль…")

    done, text = download_and_install(release, progress=progress, cancelled=lambda: token.is_cancelled)
    token.checkpoint()
    if not done:
        raise UpdatePipelineError(text)
    on_stage(text)


def run_update_install(
    requested_version: str,
    *,
    token: CancellationToken,
    dpi: DpiGuard,
    on_stage: Callable[[str], None],
    on_progress: Callable[[int, int, int], None] | None = None,
    on_downloaded: Callable[[], None] = lambda: None,
    start_installation: Callable[[InstallerHandoff], bool] = start_supervised_installation,
    splash: RestartSplashSpec | None = None,
    show_splash: Callable[[RestartSplashSpec | None], bool] = show_restart_splash,
    start_in_tray: bool = False,
) -> None:
    """Скачивает, проверяет и передаёт установщик наблюдателю.

    Возвращается только после успешной передачи. Любая неудача —
    ``UpdatePipelineError`` с понятным текстом; DPI к этому моменту уже
    запущен обратно.

    ``start_in_tray`` — новая версия откроется в трее: так ставится
    обновление, найденное, пока программа была свёрнута в трей.
    """
    if _installs_system_packages():
        _run_package_install(requested_version, token=token, on_stage=on_stage, on_progress=on_progress)
        return
    launched = False
    try:
        # Сначала — по файлам: качается только изменившееся, новая версия
        # ставит себя сама. Любой сбой до её запуска — установщик, как раньше.
        artifact = None
        try:
            on_stage("Проверка выпуска…")
            artifact = resolve_artifact(requested_version=requested_version)
        except (UpdateCancelled, LocalWriteError, UpdateNotNeeded):
            raise
        except UpdatePipelineError:
            # Ниже — тот же путь, что раньше: повтор с остановкой DPI (список
            # выпуска мог не скачаться из-за него) и установщик целиком.
            artifact = None
        if artifact is not None and install_by_files(
            artifact, token=token, dpi=dpi, on_stage=on_stage, on_progress=on_progress,
            on_downloaded=on_downloaded, splash=splash, show_splash=show_splash, start_in_tray=start_in_tray,
        ):
            launched = True
            return
        try:
            handoff = _resolve_and_download(
                requested_version, token=token, on_stage=on_stage, on_progress=on_progress, artifact=artifact
            )
        except (UpdateCancelled, LocalWriteError):
            raise
        except UpdatePipelineError as first_error:
            if not dpi.is_running():
                raise
            log(f"Обновление не скачалось при работающем DPI: {first_error}", UPDATE_LOG_LEVEL)
            on_stage("Остановка DPI и повтор скачивания…")
            dpi.stop(reason="updater_download_connectivity", update_runtime_state=False)
            handoff = _resolve_and_download(
                requested_version, token=token, on_stage=on_stage, on_progress=on_progress
            )

        on_downloaded()
        _note_setup_path(handoff)
        token.checkpoint()
        if dpi.is_running():
            on_stage("Остановка DPI перед установкой…")
            dpi.stop(reason="updater_installer_handoff", update_runtime_state=False)
        token.checkpoint()
        on_stage("Запуск установщика…")
        if start_in_tray:
            handoff = handoff.starting_in_tray()
        if not start_installation(handoff):
            raise HandoffError("Не удалось запустить установщик")
        launched = True
        # Окно-продолжение встаёт на место окна обновления до закрытия
        # программы: пустого экрана между версиями нет. Его сбой обновлению
        # не мешает — наблюдатель уже ведёт установку.
        if splash is not None:
            try:
                show_splash(splash)
            except Exception as exc:
                log(f"Окно-продолжение не показано: {exc}", UPDATE_LOG_LEVEL)
    except UpdatePipelineError:
        raise
    except Exception as exc:
        raise UpdatePipelineError(str(exc) or type(exc).__name__) from exc
    finally:
        if not launched:
            dpi.restore()


def install_by_files(
    artifact: UpdateArtifact,
    *,
    token: CancellationToken,
    dpi: DpiGuard,
    on_stage: Callable[[str], None],
    on_progress: Callable[[int, int, int], None] | None,
    on_downloaded: Callable[[], None],
    splash: RestartSplashSpec | None,
    show_splash: Callable[[RestartSplashSpec | None], bool],
    start_in_tray: bool,
    prepare=file_update.prepare,
    launch=file_update.launch,
) -> bool:
    """Обновление по файлам; True — новая версия взялась ставить себя.

    False — этот путь не подошёл или сорвался до запуска новой версии:
    вызывающий код ставит установщиком. Отмена пробрасывается как есть.
    """
    from zapret_update.fetch import FetchCancelled

    if not file_update.is_available(artifact.signed):
        return False
    try:
        plan_path = prepare(
            artifact.signed,
            channel=CHANNEL,
            current_version=APP_VERSION,
            start_in_tray=start_in_tray,
            cancelled=lambda: token.is_cancelled,
            on_stage=on_stage,
            on_progress=on_progress,
            on_planned=lambda size: outcome.note_path(artifact.signed.manifest.version, outcome.VIA_FILES, size),
        )
    except FetchCancelled:
        raise UpdateCancelled("Обновление остановлено") from None
    except Exception as exc:  # noqa: BLE001 — запасной путь есть всегда
        log(f"Обновление по файлам не подготовлено, ставим установщиком: {exc}", UPDATE_LOG_LEVEL)
        return False
    on_downloaded()
    token.checkpoint()
    if not dpi.is_running():
        pass  # обход выключен — ни останавливать, ни передавать нечего
    elif file_update.keeps_engine(plan_path):
        # Движок в обновлении не меняется: обход работает всё обновление, а
        # новая версия передаст работу своему движку без разрыва.
        log("Обход не останавливается: новая версия примет движок без разрыва", UPDATE_LOG_LEVEL)
    else:
        on_stage("Остановка DPI перед установкой…")
        dpi.stop(reason="updater_installer_handoff", update_runtime_state=False)
    token.checkpoint()
    on_stage("Запуск новой версии…")
    try:
        started = launch(plan_path)
    except Exception as exc:  # noqa: BLE001
        log(f"Новая версия не запустилась для установки, ставим установщиком: {exc}", UPDATE_LOG_LEVEL)
        started = False
    if not started:
        return False
    if splash is not None:
        try:
            show_splash(splash)
        except Exception as exc:
            log(f"Окно-продолжение не показано: {exc}", UPDATE_LOG_LEVEL)
    return True


__all__ = [
    "download_and_stage",
    "install_by_files",
    "resolve_artifact",
    "run_update_install",
]
