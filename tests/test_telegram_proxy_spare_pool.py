"""Запасные соединения Telegram Proxy: клиент забирает запасное, пока закрывается устаревшее."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace


def test_a_spare_taken_while_an_old_one_closes_does_not_stop_the_refill():
    from telegram_proxy.proxy import pool as pool_module

    async def scenario():
        clock = SimpleNamespace(now=1000.0)
        pools = [value for value in vars(pool_module).values()
                 if isinstance(value, type) and hasattr(value, "_refill")]
        spare_pool = pools[0].__new__(pools[0])
        spares: list = []

        class Spare:
            def __init__(self, on_close=None):
                self.on_close, self.closed = on_close, 0

            async def close(self):
                self.closed += 1
                if self.on_close:
                    self.on_close()

        second = Spare()
        first = Spare(on_close=lambda: spares.remove(second))  # take() забрал второй, пока закрывался первый
        spares += [first, second]
        spare_pool.__dict__.update(
            _closed=False, _clock=lambda: clock.now, _demand_at={"k": 1000.0}, _spares={"k": spares},
            _burst_until={}, _targets={}, _tasks={}, _wake={}, _usable=lambda spare: False,
        )
        await spare_pool._refill("k", first=False)
        return first.closed, second.closed

    assert asyncio.run(scenario()) == (1, 0)
