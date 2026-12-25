"""premium status / pair / refresh / test / reset: the subscription of this computer."""

from __future__ import annotations

from cli.model import Command, CommandCall, CommandFailed, CommandResult


def status(core, _call: CommandCall) -> CommandResult:
    state = core.ui_state.snapshot()
    data = {"known": state.subscription_known, "premium": state.subscription_is_premium, "days_remaining": state.subscription_days_remaining}
    if not data["known"]:
        return CommandResult("Premium ещё не проверен: сервер не ответил или проверка не закончилась.", data)
    left = "" if data["days_remaining"] is None else f", осталось дней: {data['days_remaining']}"
    return CommandResult(f"Premium {'активен' if data['premium'] else 'не активен'}{left}", data)


def pair(core, _call: CommandCall) -> CommandResult:
    result = core.premium.start_pairing()
    ok, message, code = result
    if not ok or not code:
        raise CommandFailed(str(message or "Код не получен."), payload=result)
    if not _call.from_window:
        core.in_window_thread(lambda: core.premium.request_status_refresh(force=True))  # the program waits for the answer of the bot
    return CommandResult(f"Код привязки: {code}. Отправьте его боту Premium в Telegram.", {"code": str(code)}, payload=result)


def refresh(core, call: CommandCall) -> CommandResult:
    force = not call.has("--soft")
    core.in_window_thread(lambda: core.premium.request_status_refresh(force=force))
    return CommandResult("Проверка Premium запрошена, итог покажет premium status.")


def test(core, _call: CommandCall) -> CommandResult:
    result = core.premium.test_connection()
    ok, message = result
    if not ok:
        raise CommandFailed(str(message), payload=result)
    return CommandResult(str(message), payload=result)


def reset(core, call: CommandCall) -> CommandResult:
    if not call.from_window and not call.has("--yes"):
        raise CommandFailed("Привязка Premium к этому компьютеру будет удалена. Если это нужно, добавьте --yes.")
    core.premium.reset_premium_storage()
    if not call.from_window:
        core.in_window_thread(core.premium.apply_local_reset)
    return CommandResult("Привязка Premium удалена с этого компьютера.")


COMMANDS = (
    Command(("premium", "status"), "активен ли Premium и сколько осталось дней", status),
    Command(("premium", "pair"), "получить код привязки для бота", pair, changes=True),
    Command(("premium", "refresh"), "спросить сервер о подписке заново", refresh, flags=("--soft",), changes=True),
    Command(("premium", "test"), "отвечает ли сервер Premium", test),
    Command(("premium", "reset"), "удалить привязку Premium с этого компьютера", reset, flags=("--yes",), changes=True),
)
