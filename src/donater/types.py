# donater/types.py

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ActivationStatus:
    is_activated: bool
    days_remaining: Optional[int]
    expires_at: Optional[str]
    status_message: str
    # When known from server response: whether device is linked/recognized.
    # None means "unknown" (client will fallback to local token presence).
    is_linked: Optional[bool] = None
    subscription_level: str = "–"
    source: str = "api"
    # Свежий код привязки ещё ждёт подтверждения в Telegram-боте.
    pairing_pending: bool = False
    # Сервер в этот раз не ответил из-за сети (а не отказал по существу).
    network_failed: bool = False
    # Сколько секунд осталось до конца тарифа по подписанному ответу (None — неизвестно).
    seconds_left: Optional[int] = None
    # Сервер подтвердил: устройство привязано, а тариф закончился. Новый код пары не нужен, доступ вернётся после оплаты.
    subscription_ended: bool = False
