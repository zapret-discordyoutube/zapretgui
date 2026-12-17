from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(slots=True)
class OrchestraStateTransition:
    next_state: str | None


@dataclass(slots=True)
class OrchestraParsedStrategyLine:
    domain: str
    strategy: str
    protocol: str


@dataclass(slots=True)
class OrchestraMonitoringPlan:
    reset_log_position: bool
    queue_timer_interval_ms: int | None
    update_timer_interval_ms: int | None
    run_update_now: bool


@dataclass(slots=True)
class OrchestraLogHistoryEntryPlan:
    text: str
    log_id: str | None
    is_current: bool
    is_placeholder: bool


@dataclass(slots=True)
class OrchestraLogHistoryPlan:
    entries: list[OrchestraLogHistoryEntryPlan]


@dataclass(slots=True)
class OrchestraHistoryActionPlan:
    message_text: str


@dataclass(slots=True)
class OrchestraRunnerActionPlan:
    messages: list[str]
    refresh_learned: bool


@dataclass(slots=True)
class OrchestraStatusDisplayPlan:
    icon_color: str
    label_text: str
    label_color: str


@dataclass(slots=True)
class OrchestraClearLearnedButtonPlan:
    action: str
    text: str
    icon_name: str
    icon_color: str


@dataclass(slots=True)
class OrchestraContextActionPlan:
    action_id: str
    label: str


@dataclass(slots=True)
class OrchestraContextMenuPlan:
    actions: list[OrchestraContextActionPlan]
    has_strategy_actions: bool


@dataclass(slots=True)
class OrchestraUpdateCyclePlan:
    next_state: str | None
    refresh_learned: bool
    refresh_history: bool


@dataclass(slots=True)
class OrchestraLearnedDataPlan:
    data: dict


@dataclass(slots=True)
class OrchestraRunnerBindingPlan:
    callback_attached: bool


def is_direct_runtime_running(runtime_feature) -> bool:
    return bool(runtime_feature.is_running())


def build_status_display_plan(
    *,
    state: str,
    idle_state: str,
    learning_state: str,
    running_state: str,
    unlocked_state: str,
    idle_text: str,
    learning_text: str,
    running_text: str,
    unlocked_text: str,
    idle_color: str,
) -> OrchestraStatusDisplayPlan:
    if state == running_state:
        return OrchestraStatusDisplayPlan(
            icon_color="#4CAF50",
            label_text=running_text,
            label_color="#4CAF50",
        )
    if state == learning_state:
        return OrchestraStatusDisplayPlan(
            icon_color="#FF9800",
            label_text=learning_text,
            label_color="#FF9800",
        )
    if state == unlocked_state:
        return OrchestraStatusDisplayPlan(
            icon_color="#F44336",
            label_text=unlocked_text,
            label_color="#F44336",
        )
    return OrchestraStatusDisplayPlan(
        icon_color=idle_color,
        label_text=idle_text,
        label_color=idle_color,
    )

def build_clear_learned_button_plan(
    *,
    pending: bool,
    default_text: str,
    pending_text: str,
    done_text: str,
    fg_color: str,
) -> OrchestraClearLearnedButtonPlan:
    if pending:
        return OrchestraClearLearnedButtonPlan(
            action="confirm",
            text=pending_text,
            icon_name="fa5s.trash-alt",
            icon_color="#ff6b6b",
        )
    if done_text:
        return OrchestraClearLearnedButtonPlan(
            action="done",
            text=done_text,
            icon_name="fa5s.trash-alt",
            icon_color="#ff6b6b",
        )
    return OrchestraClearLearnedButtonPlan(
        action="arm",
        text=default_text,
        icon_name="fa5s.redo-alt",
        icon_color=fg_color,
    )

def build_context_menu_plan(
    *,
    domain: str | None,
    strategy: str | None,
    is_blocked: bool,
    copy_label: str,
    lock_label: str | None,
    block_label: str | None,
    unblock_label: str | None,
    whitelist_label: str | None,
) -> OrchestraContextMenuPlan:
    actions = [OrchestraContextActionPlan(action_id="copy", label=copy_label)]
    has_strategy_actions = False

    if domain:
        if strategy and lock_label:
            actions.append(OrchestraContextActionPlan(action_id="lock", label=lock_label))
            has_strategy_actions = True
            if is_blocked and unblock_label:
                actions.append(OrchestraContextActionPlan(action_id="unblock", label=unblock_label))
            elif (not is_blocked) and block_label:
                actions.append(OrchestraContextActionPlan(action_id="block", label=block_label))

        if whitelist_label:
            actions.append(OrchestraContextActionPlan(action_id="whitelist", label=whitelist_label))
            has_strategy_actions = True

    return OrchestraContextMenuPlan(
        actions=actions,
        has_strategy_actions=has_strategy_actions,
    )
def build_start_monitoring_plan() -> OrchestraMonitoringPlan:
    return OrchestraMonitoringPlan(
        reset_log_position=True,
        queue_timer_interval_ms=50,
        update_timer_interval_ms=5000,
        run_update_now=True,
    )

def build_stop_monitoring_plan() -> OrchestraMonitoringPlan:
    return OrchestraMonitoringPlan(
        reset_log_position=False,
        queue_timer_interval_ms=None,
        update_timer_interval_ms=None,
        run_update_now=False,
    )

def detect_state_from_line(*, line: str, current_state: str, idle_state: str, learning_state: str, running_state: str, unlocked_state: str) -> OrchestraStateTransition:
    # "UNLOCKED:" contains "LOCKED:" : the unlock is checked first
    if "🔓" in line or "UNLOCKED:" in line:
        return OrchestraStateTransition(next_state=unlocked_state)

    if "🔒" in line or "LOCKED:" in line:
        return OrchestraStateTransition(next_state=running_state)

    if "DPI CHANGED" in line or "RESET:" in line:
        return OrchestraStateTransition(next_state=learning_state)

    if "✓" in line or "SUCCESS:" in line or "✗" in line or "FAIL:" in line:
        if current_state in (idle_state, unlocked_state):
            return OrchestraStateTransition(next_state=learning_state)
        return OrchestraStateTransition(next_state=None)

    return OrchestraStateTransition(next_state=None)

def matches_filter(*, text: str, domain_filter: str, protocol_filter: str) -> bool:
    normalized_domain = str(domain_filter or "").strip().lower()
    if normalized_domain and normalized_domain not in text.lower():
        return False

    protocol = str(protocol_filter or "all").strip().lower()
    if protocol == "all":
        return True

    text_upper = text.upper()
    if protocol == "tls":
        return "[TLS]" in text_upper or "TLS" in text_upper
    if protocol == "http":
        return "[HTTP]" in text_upper or "HTTP" in text_upper
    if protocol == "udp":
        return any(f"[{key.upper()}]" in text_upper for key in _UDP_POOLS)
    if protocol == "success":
        return "SUCCESS" in text_upper or "✓" in text
    if protocol == "fail":
        return "FAIL" in text_upper or "✗" in text or "X " in text
    return True

def filter_lines(*, lines: list[str], domain_filter: str, protocol_filter: str) -> list[str]:
    return [
        line
        for line in lines
        if matches_filter(
            text=line,
            domain_filter=domain_filter,
            protocol_filter=protocol_filter,
        )
    ]

_UDP_POOLS = ("quic", "discord", "wireguard", "dns", "stun", "unknown")
# строки журнала из orchestra.native_events.format_event
_RESULT_LINE_RE = re.compile(r"(?:SUCCESS|FAIL):\s*(\S+)\s+\[([A-Za-z0-9_]+)\]\s+strategy=(\S+)")
_LOCK_LINE_RE = re.compile(r"(?<!UN)LOCKED:\s*(\S+)\s+\[([A-Za-z0-9_]+)\]\s*=\s*strategy\s+(\S+)")
_UNLOCK_LINE_RE = re.compile(r"UNLOCKED:\s*(\S+)\s+\[([A-Za-z0-9_]+)\]")


def parse_log_line_for_strategy(line: str) -> OrchestraParsedStrategyLine | None:
    for pattern in (_RESULT_LINE_RE, _LOCK_LINE_RE):
        match = pattern.search(line)
        if match:
            return OrchestraParsedStrategyLine(domain=match.group(1), strategy=match.group(3), protocol=match.group(2).lower())
    match = _UNLOCK_LINE_RE.search(line)
    if match:
        return OrchestraParsedStrategyLine(domain=match.group(1), strategy="", protocol=match.group(2).lower())
    return None


def build_log_history_plan(*, logs: list[dict], current_suffix_text: str, none_text: str) -> OrchestraLogHistoryPlan:
    entries: list[OrchestraLogHistoryEntryPlan] = []
    for log_info in logs:
        is_current = bool(log_info.get("is_current", False))
        prefix = "▶ " if is_current else "  "
        suffix = current_suffix_text if is_current else ""
        text = f"{prefix}{log_info['created']} | {log_info['size_str']}{suffix}"
        entries.append(
            OrchestraLogHistoryEntryPlan(
                text=text,
                log_id=str(log_info["id"]),
                is_current=is_current,
                is_placeholder=False,
            )
        )

    if not entries:
        entries.append(
            OrchestraLogHistoryEntryPlan(
                text=none_text,
                log_id=None,
                is_current=False,
                is_placeholder=True,
            )
        )

    return OrchestraLogHistoryPlan(entries=entries)

def build_log_history_view_plan(*, log_id: str, has_content: bool) -> OrchestraHistoryActionPlan:
    if has_content:
        return OrchestraHistoryActionPlan(
            message_text=f"\n[INFO] === Загружен лог: {log_id} ===",
        )
    return OrchestraHistoryActionPlan(
        message_text=f"[ERROR] Не удалось прочитать лог: {log_id}",
    )

def build_log_history_delete_plan(*, log_id: str, deleted: bool) -> OrchestraHistoryActionPlan:
    if deleted:
        return OrchestraHistoryActionPlan(
            message_text=f"[INFO] Удалён лог: {log_id}",
        )
    return OrchestraHistoryActionPlan(
        message_text="[WARNING] Не удалось удалить лог (возможно, активный)",
    )

def build_log_history_clear_all_plan(*, deleted_count: int) -> OrchestraHistoryActionPlan:
    if deleted_count > 0:
        return OrchestraHistoryActionPlan(
            message_text=f"[INFO] Удалено {deleted_count} лог-файлов",
        )
    return OrchestraHistoryActionPlan(
        message_text="[INFO] Нет логов для удаления",
    )

def lock_strategy(runner, *, domain: str, strategy: str, protocol: str, ignored_target: bool) -> OrchestraRunnerActionPlan:
    if ignored_target:
        return OrchestraRunnerActionPlan(
            messages=[f"[WARNING] {domain} относится к Telegram Proxy модулю и не управляется оркестратором"],
            refresh_learned=False,
        )
    if not strategy:
        return OrchestraRunnerActionPlan(
            messages=["[WARNING] Невозможно залочить: стратегия неизвестна"],
            refresh_learned=False,
        )
    if runner is None:
        return OrchestraRunnerActionPlan(
            messages=["[ERROR] Оркестратор не инициализирован"],
            refresh_learned=False,
        )

    runner.locked_manager.lock(domain, strategy, protocol, user_lock=True)
    messages = [f"[INFO] [USER] 🔒 Залочена стратегия {strategy} для {domain} [{protocol.upper()}]"]
    is_running = runner.is_running()
    if is_running:
        messages.append("[INFO] Применяю user lock (перезапуск)...")
        runner.stop()
        if runner.start():
            messages.append("[INFO] ✓ User lock применён")
        else:
            messages.append("[ERROR] Не удалось перезапустить оркестратор")
    else:
        messages.append("[WARNING] Оркестратор не запущен, user lock сохранён в базе оркестратора")

    return OrchestraRunnerActionPlan(messages=messages, refresh_learned=True)

def block_strategy(runner, *, domain: str, strategy: str, protocol: str, ignored_target: bool) -> OrchestraRunnerActionPlan:
    if ignored_target:
        return OrchestraRunnerActionPlan(
            messages=[f"[WARNING] {domain} относится к Telegram Proxy модулю и не управляется оркестратором"],
            refresh_learned=False,
        )
    if not strategy:
        return OrchestraRunnerActionPlan(
            messages=["[WARNING] Невозможно заблокировать: стратегия неизвестна"],
            refresh_learned=False,
        )
    if runner is None:
        return OrchestraRunnerActionPlan(
            messages=["[ERROR] Оркестратор не инициализирован"],
            refresh_learned=False,
        )

    runner.blocked_manager.block(domain, strategy, protocol)
    messages = [f"[INFO] 🚫 Заблокирована стратегия {strategy} для {domain} [{protocol.upper()}]"]
    if runner.is_running():
        messages.append("[INFO] Перезапуск оркестратора для применения блокировки...")
        runner.restart()

    return OrchestraRunnerActionPlan(messages=messages, refresh_learned=True)

def unblock_strategy(runner, *, domain: str, strategy: str, protocol: str) -> OrchestraRunnerActionPlan:
    if runner is None:
        return OrchestraRunnerActionPlan(
            messages=["[ERROR] Оркестратор не инициализирован"],
            refresh_learned=False,
        )

    runner.blocked_manager.unblock(domain, strategy)
    messages = [f"[INFO] ✅ Разблокирована стратегия {strategy} для {domain} [{protocol.upper()}]"]
    if runner.is_running():
        messages.append("[INFO] Перезапуск оркестратора для применения разблокировки...")
        runner.restart()

    return OrchestraRunnerActionPlan(messages=messages, refresh_learned=True)

def add_to_whitelist(runner, *, domain: str) -> OrchestraRunnerActionPlan:
    if runner is None:
        return OrchestraRunnerActionPlan(
            messages=["[ERROR] Оркестратор не инициализирован"],
            refresh_learned=False,
        )

    if runner.add_to_whitelist(domain):
        return OrchestraRunnerActionPlan(
            messages=[f"[INFO] ✅ Добавлен в белый список: {domain}"],
            refresh_learned=False,
        )
    return OrchestraRunnerActionPlan(
        messages=[f"[WARNING] Не удалось добавить: {domain}"],
        refresh_learned=False,
    )

def build_update_cycle_plan(*, runner_alive: bool) -> OrchestraUpdateCyclePlan:
    return OrchestraUpdateCyclePlan(
        next_state=None if runner_alive else "idle",
        refresh_learned=bool(runner_alive),
        refresh_history=True,
    )

def build_learned_data_plan(learned_data: dict | None) -> OrchestraLearnedDataPlan:
    if isinstance(learned_data, dict):
        return OrchestraLearnedDataPlan(data=learned_data)
    return OrchestraLearnedDataPlan(data={'tls': {}, 'http': {}, 'udp': {}})

def build_learned_data_plan_from_runner(runner) -> OrchestraLearnedDataPlan:
    if runner is None:
        return OrchestraLearnedDataPlan(data={'tls': {}, 'http': {}, 'udp': {}})
    try:
        return OrchestraLearnedDataPlan(data=runner.get_learned_data())
    except Exception:
        return OrchestraLearnedDataPlan(data={'tls': {}, 'http': {}, 'udp': {}})

def ensure_output_callback(runner, callback) -> OrchestraRunnerBindingPlan:
    if runner is None:
        return OrchestraRunnerBindingPlan(callback_attached=False)
    try:
        if getattr(runner, "output_callback", None) is None:
            runner.set_output_callback(callback)
            return OrchestraRunnerBindingPlan(callback_attached=True)
    except Exception:
        return OrchestraRunnerBindingPlan(callback_attached=False)
    return OrchestraRunnerBindingPlan(callback_attached=False)
