from __future__ import annotations


class AppearanceFeature:
    def __init__(self) -> None:
        self._followers: list = []

    def save(self, action: str, value=None):
        return self._appearance().save_appearance(action, value)

    def load(self):
        return self._appearance().load_page_initial_state()

    def follow(self, on_change) -> None:
        """``on_change(action, value)`` in the window thread: the look was changed not by the page (zapret-cli, the tray)."""
        self._followers.append(on_change)

    def tell_followers(self, action: str, value) -> None:
        for on_change in tuple(self._followers):
            on_change(action, value)

    @staticmethod
    def _appearance():
        import settings.appearance as appearance_settings

        return appearance_settings

    def create_initial_state_load_worker(self, request_id: int, *, parent=None):
        from settings.appearance_workers import AppearanceInitialStateLoadWorker

        return AppearanceInitialStateLoadWorker(
            request_id,
            load_page_initial_state=lambda: self.load(),
            parent=parent,
        )

    def create_appearance_save_worker(
        self,
        request_id: int,
        *,
        action: str,
        value=None,
        context_extra: dict | None = None,
        parent=None,
    ):
        from settings.appearance_workers import AppearanceSettingsSaveWorker

        return AppearanceSettingsSaveWorker(
            request_id,
            action=action,
            value=value,
            context_extra=context_extra,
            save=self.save,
            parent=parent,
        )

    def create_premium_reset_worker(self, *, restore: bool = False, parent=None):
        """Снять Premium-оформление (тариф закончился) или вернуть снятое (оплачен)."""
        from settings.appearance_workers import AppearancePremiumResetWorker

        appearance = self._appearance()
        return AppearancePremiumResetWorker(
            reset_premium_appearance=appearance.restore_premium_appearance if restore else appearance.reset_premium_appearance,
            parent=parent,
        )

    def create_rkn_background_options_load_worker(self, request_id: int, *, parent=None):
        from settings.appearance_workers import AppearanceRknBackgroundOptionsLoadWorker
        from settings.appearance_backgrounds import get_rkn_background_options

        return AppearanceRknBackgroundOptionsLoadWorker(
            request_id,
            load_rkn_background=lambda: self._appearance().load_rkn_background(),
            get_rkn_background_options=get_rkn_background_options,
            parent=parent,
        )

    def create_windows_accent_load_worker(self, request_id: int, *, parent=None):
        from settings.appearance_workers import AppearanceWindowsAccentLoadWorker

        return AppearanceWindowsAccentLoadWorker(
            request_id,
            load_windows_system_accent=lambda: self._appearance().load_windows_system_accent(),
            parent=parent,
        )


def build_appearance_feature() -> AppearanceFeature:
    return AppearanceFeature()


__all__ = ["AppearanceFeature", "build_appearance_feature"]
