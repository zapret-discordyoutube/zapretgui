"""Background workers of the pages whose work is a command of the program (package cli).

The worker keeps the page alive while the command runs and turns the answer into what the page shows. The action itself is
in the command: nothing here changes a preset or a profile.
"""

from __future__ import annotations

from cli.bus import payload_of


def _run(commands, name: str, **options):
    """The answer of the command; an unexpected failure comes back as the original exception."""
    outcome = commands.run(name, options={f"--{key.replace('_', '-')}": value for key, value in options.items()})
    if outcome.ok or outcome.data.get("not_found"):
        return outcome
    raise outcome.error or RuntimeError(outcome.text)


def preset_activate_worker_factory(commands):
    """«Мои пресеты» and the tray menu: preset select."""

    def _create(
        request_id: int,
        *,
        launch_method: str,
        file_name: str,
        display_name: str,
        activate_error_level: str,
        activate_error_mode: str,
        parent=None,
    ):
        from presets.user_presets_action_results import UserPresetActivationResult
        from presets.user_presets_action_workers import UserPresetActivateWorker

        def _activate(*, file_name: str, display_name: str) -> UserPresetActivationResult:
            shown = str(display_name or file_name or "").strip()
            try:
                outcome = _run(commands, "preset select", mode=launch_method, file=file_name)
            except Exception as exc:
                friendly = str(activate_error_mode or "") == "friendly"
                return UserPresetActivationResult(
                    ok=False,
                    log_level="ERROR",
                    log_message=f"Ошибка активации пресета: {exc}",
                    infobar_level=activate_error_level,
                    infobar_title="Ошибка",
                    infobar_content=f"Не удалось активировать пресет '{shown}'" if friendly else f"Ошибка: {exc}",
                    activated_file_name=None,
                )
            already = bool(outcome.data.get("already"))
            return UserPresetActivationResult(
                ok=True,
                log_level="DEBUG" if already else "INFO",
                log_message=f"Пресет '{shown}' уже выбран" if already else f"Активирован пресет '{shown}'",
                infobar_level=None,
                infobar_title="",
                infobar_content="",
                activated_file_name=str(outcome.data.get("preset") or file_name),
            )

        return UserPresetActivateWorker(request_id, _activate, file_name=file_name, display_name=display_name, parent=parent)

    return _create


def _set_profile_enabled(commands, launch_method: str):
    def _set(profile_key: str, enabled: bool, filter_kind: str = "", filter_value: str = "") -> str | None:
        outcome = _run(
            commands,
            "profile on" if enabled else "profile off",
            mode=launch_method,
            key=profile_key,
            filter_kind=filter_kind,
            filter_value=filter_value,
        )
        return outcome.data.get("key")

    return _set


def profile_enabled_save_worker_factory(commands, *, load_profile_setup):
    """The switch on the page of a profile: profile on / profile off."""

    def _create(
        request_id: int,
        launch_method: str,
        *,
        profile_key: str,
        enabled: bool,
        filter_kind: str = "",
        filter_value: str = "",
        parent=None,
    ):
        from profile.profile_setup_loader import ProfileEnabledSaveWorker

        return ProfileEnabledSaveWorker(
            request_id,
            _set_profile_enabled(commands, launch_method),
            lambda key: load_profile_setup(launch_method, key),
            profile_key=profile_key,
            enabled=enabled,
            filter_kind=filter_kind,
            filter_value=filter_value,
            parent=parent,
        )

    return _create


def profile_context_action_worker_factory(commands, *, list_profiles):
    """The menu of a profile in the list: profile on / off / copy / delete."""

    def _create(request_id: int, launch_method: str, *, action: str, profile_key: str, enabled: bool | None = None, parent=None):
        from profile.profile_setup_loader import ProfilePresetProfileActionWorker, load_profile_item_from_payload

        return ProfilePresetProfileActionWorker(
            request_id,
            _set_profile_enabled(commands, launch_method),
            lambda key: _run(commands, "profile copy", mode=launch_method, key=key).data.get("key"),
            lambda key: bool(_run(commands, "profile delete", mode=launch_method, key=key).data.get("deleted")),
            lambda key: load_profile_item_from_payload(lambda: list_profiles(launch_method), key),
            action=action,
            profile_key=profile_key,
            enabled=enabled,
            parent=parent,
        )

    return _create


def profile_strategy_apply_worker_factory(commands, *, load_profile_setup):
    """A click on a ready strategy: profile strategy."""

    def _create(request_id: int, launch_method: str, *, profile_key: str, strategy_id: str, parent=None):
        from profile.profile_setup_loader import ProfileStrategyApplyWorker

        def _apply(*, profile_key: str, strategy_id: str):
            return payload_of(commands.run("profile strategy", options={"--mode": launch_method, "--key": profile_key, "--id": strategy_id}))

        return ProfileStrategyApplyWorker(request_id, _apply, lambda key: load_profile_setup(launch_method, key), profile_key, strategy_id, parent)

    return _create


__all__ = [
    "profile_strategy_apply_worker_factory",
    "preset_activate_worker_factory",
    "profile_context_action_worker_factory",
    "profile_enabled_save_worker_factory",
]
