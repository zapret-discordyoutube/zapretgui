from __future__ import annotations

from dataclasses import dataclass

from donater.premium_display import (
    TIER_ACTIVE,
    TIER_URGENT,
    TIER_WARNING,
    PremiumDisplay,
    build_premium_display,
)
from utils.hidden_errors import hidden_error


@dataclass(slots=True)
class PremiumStatusBadgePlan:
    status: str
    text_key: str
    text_default: str
    text_kwargs: dict
    details_key: str | None
    details_default: str
    details_kwargs: dict


@dataclass(slots=True)
class PremiumDaysPlan:
    kind: str
    value: int


@dataclass(slots=True)
class PremiumActivationStatusPlan:
    text_key: str | None
    text_default: str
    text_kwargs: dict
    text: str


@dataclass(slots=True)
class PremiumServerStatusPlan:
    mode: str
    message: str
    success: bool | None


@dataclass(slots=True)
class PremiumStatusCheckPlan:
    valid: bool
    is_premium: bool
    days_remaining: int | None
    is_linked: bool
    # Свежий код ещё ждёт подтверждения в боте — его нельзя прятать и стирать.
    pairing_pending: bool
    hide_activation_section: bool
    badge_plan: PremiumStatusBadgePlan
    days_plan: PremiumDaysPlan


@dataclass(slots=True)
class PremiumPairCodeStartPlan:
    activation_in_progress: bool
    clear_key_input: bool
    activate_enabled: bool
    activate_text_key: str
    activate_text_default: str
    activation_status_plan: PremiumActivationStatusPlan


@dataclass(slots=True)
class PremiumPairCodeResultPlan:
    activation_in_progress: bool
    activate_enabled: bool
    activate_text_key: str
    activate_text_default: str
    clear_key_input: bool
    key_input_text: str
    copy_to_clipboard: bool
    activation_status_plan: PremiumActivationStatusPlan
    update_device_info: bool
    # Код создан: владелец статуса должен начать ждать подтверждение бота.
    pairing_started: bool


@dataclass(slots=True)
class PremiumConnectionTestPlan:
    connection_in_progress: bool
    test_enabled: bool
    test_text_key: str
    test_text_default: str
    server_status_plan: PremiumServerStatusPlan


@dataclass(slots=True)
class PremiumResetPlan:
    clear_pair_input: bool
    activation_status_plan: PremiumActivationStatusPlan
    badge_plan: PremiumStatusBadgePlan
    days_plan: PremiumDaysPlan
    show_activation_section: bool


@dataclass(slots=True)
class PremiumDeviceInfoPlan:
    device_id_text_key: str
    device_id_text_default: str
    device_id_kwargs: dict
    saved_key_text: str
    last_check_text_key: str
    last_check_text_default: str
    last_check_kwargs: dict


@dataclass(slots=True)
class PremiumWorkerGatePlan:
    can_start: bool


@dataclass(slots=True)
class PremiumClosePlan:
    should_quit_thread: bool
    wait_timeout_ms: int


@dataclass(slots=True)
class PremiumPageInitPlan:
    ensure_checker_once: bool
    init_server_status_plan: PremiumServerStatusPlan


def build_page_init_plan(*, runtime_initialized: bool) -> PremiumPageInitPlan:
    return PremiumPageInitPlan(
        ensure_checker_once=not bool(runtime_initialized),
        init_server_status_plan=build_server_status_plan(mode="idle"),
    )

_DAYS_KIND_BY_TIER = {
    TIER_ACTIVE: "normal",
    TIER_WARNING: "warning",
    TIER_URGENT: "urgent",
}


def build_premium_display_plans(display: PremiumDisplay) -> tuple[PremiumStatusBadgePlan, PremiumDaysPlan]:
    """Карточка статуса и подпись дней по общим правилам donater.premium_display."""
    if not display.is_premium:
        return (
            PremiumStatusBadgePlan(
                status="neutral",
                text_key="page.premium.status.inactive.title",
                text_default="Подписка не активна",
                text_kwargs={},
                details_key=None,
                details_default="",
                details_kwargs={},
            ),
            PremiumDaysPlan(kind="none", value=0),
        )

    if display.tier == TIER_URGENT:
        title_key = "page.premium.status.expiring_soon.title"
        title_default = "Скоро истекает!"
    else:
        title_key = "page.premium.status.active.title"
        title_default = "Подписка активна"

    if display.days is None:
        return (
            PremiumStatusBadgePlan(
                status="active",
                text_key=title_key,
                text_default=title_default,
                text_kwargs={},
                details_key=None,
                details_default="",
                details_kwargs={},
            ),
            PremiumDaysPlan(kind="none", value=0),
        )

    return (
        PremiumStatusBadgePlan(
            # ≤7 дней — жёлтое предупреждение, а не красный крест: подписка ещё работает.
            status="active" if display.tier == TIER_ACTIVE else "warning",
            text_key=title_key,
            text_default=title_default,
            text_kwargs={},
            details_key="common.premium.days_left",
            details_default="Осталось {days} {unit}",
            details_kwargs={"days": display.days},
        ),
        PremiumDaysPlan(kind=_DAYS_KIND_BY_TIER[display.tier], value=display.days),
    )

def build_activation_status_plan(
    *,
    text: str | None = None,
    text_key: str | None = None,
    text_default: str = "",
    text_kwargs: dict | None = None,
    ) -> PremiumActivationStatusPlan:
    return PremiumActivationStatusPlan(
        text_key=text_key,
        text_default=text_default,
        text_kwargs=dict(text_kwargs or {}),
        text=str(text or ""),
    )

def build_server_status_plan(*, mode: str, message: str = "", success: bool | None = None) -> PremiumServerStatusPlan:
    return PremiumServerStatusPlan(
        mode=str(mode or ""),
        message=str(message or ""),
        success=success,
    )

def build_status_check_plan(result, *, linked_hint: str, unlinked_hint: str, error_text: str = "") -> PremiumStatusCheckPlan:
    if result is None or not isinstance(result, dict):
        return PremiumStatusCheckPlan(
            valid=False,
            is_premium=False,
            days_remaining=None,
            is_linked=False,
            pairing_pending=False,
            hide_activation_section=False,
            badge_plan=PremiumStatusBadgePlan(
                status="expired",
                text_key="page.premium.status.error.title",
                text_default="Ошибка",
                text_kwargs={},
                details_key="page.premium.status.error.invalid_response",
                details_default="Неверный ответ сервера",
                details_kwargs={},
            ),
            days_plan=PremiumDaysPlan(kind="none", value=0),
        )

    if "activated" not in result:
        return PremiumStatusCheckPlan(
            valid=False,
            is_premium=False,
            days_remaining=None,
            is_linked=False,
            pairing_pending=False,
            hide_activation_section=False,
            badge_plan=PremiumStatusBadgePlan(
                status="expired",
                text_key="page.premium.status.error.title",
                text_default="Ошибка",
                text_kwargs={},
                details_key="page.premium.status.error.incomplete_response",
                details_default="Неполный ответ",
                details_kwargs={},
            ),
            days_plan=PremiumDaysPlan(kind="none", value=0),
        )

    is_premium = bool(result.get("is_premium", result.get("activated")))
    is_linked = bool(result.get("found"))
    pairing_pending = bool(result.get("pairing_pending"))
    display = build_premium_display(
        is_premium=is_premium,
        days_remaining=result.get("days_remaining") if is_premium else None,
    )
    badge_plan, days_plan = build_premium_display_plans(display)

    if is_premium:
        if display.days is None:
            # Срок неизвестен — показываем текст статуса от сервиса вместо «осталось N дней».
            badge_plan.details_default = str(result.get("status", "") or "")
        return PremiumStatusCheckPlan(
            valid=True,
            is_premium=True,
            days_remaining=display.days,
            is_linked=True,
            pairing_pending=False,
            hide_activation_section=True,
            badge_plan=badge_plan,
            days_plan=days_plan,
        )

    if result.get("subscription_ended") and not pairing_pending:
        badge_plan.status = "warning"
        badge_plan.text_key, badge_plan.text_default = "page.premium.status.ended.title", "Тариф закончился"
        badge_plan.details_key = "page.premium.status.ended.details"
        badge_plan.details_default = "Продлите подписку в боте"
    else:
        badge_plan.details_default = str(result.get("status", "") or (linked_hint if is_linked else unlinked_hint))
    return PremiumStatusCheckPlan(
        valid=True,
        is_premium=False,
        days_remaining=None,
        is_linked=is_linked,
        pairing_pending=pairing_pending,
        hide_activation_section=bool(is_linked) and not pairing_pending,
        badge_plan=badge_plan,
        days_plan=days_plan,
    )

def build_pair_code_start_plan() -> PremiumPairCodeStartPlan:
    return PremiumPairCodeStartPlan(
        activation_in_progress=True,
        clear_key_input=True,
        activate_enabled=False,
        activate_text_key="page.premium.button.create_code.loading",
        activate_text_default="Создание...",
        activation_status_plan=build_activation_status_plan(
            text_key="page.premium.activation.progress.creating_code",
            text_default="🔄 Создаю код...",
        ),
    )

def build_pair_code_result_plan(result) -> PremiumPairCodeResultPlan:
    try:
        success, message, code = result
    except Exception:
        hidden_error()
        success, message, code = False, "Неверный ответ", None

    if success:
        return PremiumPairCodeResultPlan(
            activation_in_progress=False,
            activate_enabled=True,
            activate_text_key="page.premium.button.create_code",
            activate_text_default="Создать код",
            clear_key_input=False,
            key_input_text=str(code or ""),
            copy_to_clipboard=bool(code),
            activation_status_plan=build_activation_status_plan(
                text_key="page.premium.activation.success.code_created",
                text_default="✅ Код создан примерно на 10 минут и скопирован. Отправьте его боту — приложение само обновит статус.",
            ),
            update_device_info=True,
            pairing_started=True,
        )

    return PremiumPairCodeResultPlan(
        activation_in_progress=False,
        activate_enabled=True,
        activate_text_key="page.premium.button.create_code",
        activate_text_default="Создать код",
        clear_key_input=True,
        key_input_text="",
        copy_to_clipboard=False,
        activation_status_plan=build_activation_status_plan(
            text=f"❌ {message}",
        ),
        update_device_info=True,
        pairing_started=False,
    )

def build_pair_code_error_plan(error: str) -> PremiumPairCodeResultPlan:
    return PremiumPairCodeResultPlan(
        activation_in_progress=False,
        activate_enabled=True,
        activate_text_key="page.premium.button.create_code",
        activate_text_default="Создать код",
        clear_key_input=True,
        key_input_text="",
        copy_to_clipboard=False,
        activation_status_plan=build_activation_status_plan(
            text_key="page.premium.activation.error.generic",
            text_default="❌ Ошибка: {error}",
            text_kwargs={"error": error},
        ),
        update_device_info=True,
        pairing_started=False,
    )

def build_connection_test_start_plan(*, checker_ready: bool) -> PremiumConnectionTestPlan:
    if not checker_ready:
        return PremiumConnectionTestPlan(
            connection_in_progress=False,
            test_enabled=True,
            test_text_key="page.premium.button.test_connection",
            test_text_default="Проверить соединение",
            server_status_plan=build_server_status_plan(
                mode="init_error",
                message="",
                success=False,
            ),
        )

    return PremiumConnectionTestPlan(
        connection_in_progress=True,
        test_enabled=False,
        test_text_key="page.premium.button.test_connection.loading",
        test_text_default="Проверка...",
        server_status_plan=build_server_status_plan(
            mode="checking",
            message="",
            success=None,
        ),
    )

def build_connection_test_result_plan(result) -> PremiumConnectionTestPlan:
    try:
        success, message = result
    except Exception:
        hidden_error()
        success, message = False, "Неверный ответ"

    return PremiumConnectionTestPlan(
        connection_in_progress=False,
        test_enabled=True,
        test_text_key="page.premium.button.test_connection",
        test_text_default="Проверить соединение",
        server_status_plan=build_server_status_plan(
            mode="result",
            message=str(message or ""),
            success=bool(success),
        ),
    )

def build_connection_test_error_plan(error: str) -> PremiumConnectionTestPlan:
    return PremiumConnectionTestPlan(
        connection_in_progress=False,
        test_enabled=True,
        test_text_key="page.premium.button.test_connection",
        test_text_default="Проверить соединение",
        server_status_plan=build_server_status_plan(
            mode="error",
            message=str(error or ""),
            success=False,
        ),
    )

def build_reset_plan() -> PremiumResetPlan:
    return PremiumResetPlan(
        clear_pair_input=True,
        activation_status_plan=build_activation_status_plan(text=""),
        badge_plan=PremiumStatusBadgePlan(
            status="expired",
            text_key="page.premium.status.reset.title",
            text_default="Привязка сброшена",
            text_kwargs={},
            details_key="page.premium.status.reset.details",
            details_default="Создайте новый код для привязки",
            details_kwargs={},
        ),
        days_plan=PremiumDaysPlan(kind="none", value=0),
        show_activation_section=True,
    )

def build_device_info_plan(
    *,
    device_id: str,
    device_token,
    pair_code,
    last_check,
    token_present_text: str,
    token_absent_text: str,
    pair_template_text: str,
    ) -> PremiumDeviceInfoPlan:
    parts = [
        token_present_text if device_token else token_absent_text,
    ]
    if pair_code:
        parts.append(pair_template_text.format(pair_code=pair_code))

    if last_check:
        return PremiumDeviceInfoPlan(
            device_id_text_key="page.premium.label.device_id.value",
            device_id_text_default="ID устройства: {device_id}...",
            device_id_kwargs={"device_id": device_id[:16]},
            saved_key_text=" | ".join(parts),
            last_check_text_key="page.premium.label.last_check.value",
            last_check_text_default="Последняя проверка: {date}",
            last_check_kwargs={"date": last_check.strftime('%d.%m.%Y %H:%M')},
        )

    return PremiumDeviceInfoPlan(
        device_id_text_key="page.premium.label.device_id.value",
        device_id_text_default="ID устройства: {device_id}...",
        device_id_kwargs={"device_id": device_id[:16]},
        saved_key_text=" | ".join(parts),
        last_check_text_key="page.premium.label.last_check.none",
        last_check_text_default="Последняя проверка: —",
        last_check_kwargs={},
    )

def build_worker_gate_plan(*, thread_running: bool) -> PremiumWorkerGatePlan:
    return PremiumWorkerGatePlan(can_start=not bool(thread_running))

def build_close_plan(*, thread_running: bool) -> PremiumClosePlan:
    return PremiumClosePlan(
        should_quit_thread=bool(thread_running),
        wait_timeout_ms=2000,
    )
