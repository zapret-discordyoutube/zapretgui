"""The guard against names that nothing defines (app.architecture_checks.check_no_undefined_names)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from app.architecture_checks import undefined_names


def test_a_lost_line_is_found_where_it_would_fail() -> None:
    source = "def load(self):\n    from a import Worker\n\n    return Worker(service.items)\n"
    assert undefined_names(source) == [(4, "service")]
    assert undefined_names("import os\n\nprint(os.sep, nothing)\n") == [(3, "nothing")]


def test_ordinary_code_is_left_alone() -> None:
    source = """from __future__ import annotations
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from x import Seen

def later(value: NotImported | None) -> AlsoNot:
    global _made
    _made = [item for item in os.environ if item]
    try:
        return helper(value)
    except OSError as error:
        return (lambda: error)()

def helper(value):
    inner = value

    class Box:
        size = 1
        double = size * 2

        def read(self):
            return __class__, inner, _made

    return Box, __file__, __name__, len(value)
"""
    assert undefined_names(source) == []
    assert undefined_names("from x import *\n\nprint(anything)\n") == []


def test_the_workers_of_the_profile_pages_reach_their_service() -> None:
    from app.feature_facades.profile import ProfileFeature

    service = SimpleNamespace(list_preset_order_profiles=lambda: ["order"], list_profiles=lambda: SimpleNamespace(items=()))
    commands = SimpleNamespace(_profile_preset_service=lambda _feature, _method: service)
    with patch.object(ProfileFeature, "_commands", lambda _self: commands):
        feature = object.__new__(ProfileFeature)
        order = feature.create_profile_order_load_worker(1, "zapret2_mode")
        row = feature.create_profile_item_refresh_worker(2, "zapret2_mode", old_profile_key="a", profile_key="b")
        said: list = []
        row.failed.connect(lambda *args: said.append(args))
        row.run()
    assert order is not None and said == []
