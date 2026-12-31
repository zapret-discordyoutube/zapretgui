"""Accessibility helpers for Premium page controls."""

from __future__ import annotations

from ui.accessibility import set_accessible_description, set_control_accessibility, set_state_text
from utils.hidden_errors import hidden_error


def apply_premium_instructions_accessibility(*, tr_fn, instructions_label) -> None:
    """Задаёт понятный текст инструкции Premium для экранного диктора."""

    if instructions_label is None:
        return
    try:
        text = str(instructions_label.text() or "").strip()
    except Exception:
        hidden_error()
        text = ""
    if not text:
        return
    set_state_text(instructions_label, f"Инструкция Premium: {text}")
    set_accessible_description(
        instructions_label,
        tr_fn(
            "page.premium.instructions.accessible_description",
            "Короткая инструкция, как привязать Premium через Telegram-бота.",
        ),
    )


def apply_premium_pair_code_accessibility(*, tr_fn, key_input) -> None:
    """Задаёт понятный текст поля с Premium-кодом для экранного диктора."""

    if key_input is None:
        return
    try:
        code = str(key_input.text() or "").strip()
    except Exception:
        hidden_error()
        code = ""
    if code:
        template = tr_fn("page.premium.pair_code.accessible_name_ready", "Код привязки Premium: {code}")
        try:
            name = template.format(code=code)
        except Exception:
            hidden_error()
            name = f"Код привязки Premium: {code}"
    else:
        name = tr_fn("page.premium.pair_code.accessible_name_empty", "Код привязки Premium: пока не создан")
    set_state_text(key_input, name)
    set_accessible_description(
        key_input,
        tr_fn(
            "page.premium.pair_code.accessible_description",
            "Это код, который нужно отправить Premium-боту в Telegram. Поле только показывает готовый код.",
        ),
    )


def apply_premium_button_accessibility(
    *,
    tr_fn,
    activate_btn=None,
    activate_loading: bool = False,
    open_bot_btn=None,
    open_guide_btn=None,
    refresh_btn=None,
    change_key_btn=None,
    test_btn=None,
    test_loading: bool = False,
    extend_btn=None,
) -> None:
    """Задаёт понятные имена Premium-кнопок для экранного диктора."""

    def _set_button(widget, *, name: str, description: str, mark_unavailable: bool = True) -> None:
        is_enabled = True
        try:
            is_enabled = bool(widget.isEnabled())
        except Exception:
            hidden_error()
        if mark_unavailable and not is_enabled:
            name = f"{name}, недоступно"
            description = f"{description} Сейчас недоступно: дождитесь завершения текущего действия."
        set_control_accessibility(widget, name=name, description=description)
        set_state_text(widget, name)

    if activate_btn is not None:
        _set_button(
            activate_btn,
            name=tr_fn(
                "page.premium.action.create_code.accessible_name_loading"
                if activate_loading
                else "page.premium.action.create_code.accessible_name",
                "Создание кода привязки Premium" if activate_loading else "Создать код привязки Premium",
            ),
            description=tr_fn(
                "page.premium.action.create_code.description",
                "Создаёт код, который нужно отправить Premium-боту в Telegram.",
            ),
            mark_unavailable=not activate_loading,
        )
    if open_bot_btn is not None:
        _set_button(
            open_bot_btn,
            name=tr_fn("page.premium.action.open_bot.accessible_name", "Открыть Premium-бота"),
            description=tr_fn(
                "page.premium.action.open_bot.description",
                "Открывает Telegram-бота для привязки или продления Premium.",
            ),
        )
    if open_guide_btn is not None:
        _set_button(
            open_guide_btn,
            name=tr_fn("page.premium.action.open_guide.accessible_name", "Как работает Premium"),
            description=tr_fn(
                "page.premium.action.open_guide.description",
                "Открывает в браузере страницу вики с описанием Premium и привязки компьютера.",
            ),
        )
    if refresh_btn is not None:
        _set_button(
            refresh_btn,
            name=tr_fn("page.premium.action.refresh_status.accessible_name", "Обновить Premium-статус"),
            description=tr_fn(
                "page.premium.action.refresh_status.description",
                "Повторно запросить Premium-статус и обновить данные устройства.",
            ),
        )
    if change_key_btn is not None:
        _set_button(
            change_key_btn,
            name=tr_fn("page.premium.action.reset_activation.accessible_name", "Сбросить Premium-активацию"),
            description=tr_fn(
                "page.premium.action.reset_activation.description",
                "Удаляет токен устройства, офлайн-кэш и код привязки на этом компьютере.",
            ),
        )
    if test_btn is not None:
        _set_button(
            test_btn,
            name=tr_fn(
                "page.premium.action.test_connection.accessible_name_loading"
                if test_loading
                else "page.premium.action.test_connection.accessible_name",
                "Проверка соединения Premium выполняется" if test_loading else "Проверить соединение Premium",
            ),
            description=tr_fn(
                "page.premium.action.test_connection.description",
                "Проверить доступность Premium backend и соединение с сервером.",
            ),
            mark_unavailable=not test_loading,
        )
    if extend_btn is not None:
        _set_button(
            extend_btn,
            name=tr_fn("page.premium.action.extend.accessible_name", "Продлить Premium-подписку"),
            description=tr_fn(
                "page.premium.action.extend.description",
                "Открыть Telegram-бота для продления подписки или покупки Premium.",
            ),
        )


__all__ = [
    "apply_premium_button_accessibility",
    "apply_premium_instructions_accessibility",
    "apply_premium_pair_code_accessibility",
]
