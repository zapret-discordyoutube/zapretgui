"""Смена движка оркестратора без перерыва обхода (обновление оставило прежний движок работать).

e2e 2026-12-18: прежний движок после обновления сообщает Windows свой обычный путь, поэтому остановка
«перед запуском» убивала его, и обход прерывался на секунду. Теперь новый движок стартует рядом
(--wf-dup-check=0), а прежний останавливается по номеру процесса уже после.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from winws_runtime.runtime.preset_launch_service import PresetLaunchService


class _Runner:
    def __init__(self, *, running: bool = False, pid: int = 42) -> None:
        self._running = running
        self.handoff = False
        self.running_process = SimpleNamespace(pid=pid)
        self.last_start_error = ""

    def is_running(self) -> bool:
        return self._running

    def start(self) -> bool:
        self.started_with_handoff = self.handoff
        return True


def _service(runner, method: str = "orchestra") -> PresetLaunchService:
    service = PresetLaunchService.__new__(PresetLaunchService)
    service.launch_method = method
    service._runtime_feature = SimpleNamespace(
        dependencies=SimpleNamespace(orchestra_feature=SimpleNamespace(ensure_runner=lambda: runner))
    )
    return service


def test_a_foreign_running_engine_is_handed_over_only_in_orchestra_mode():
    runner = _Runner()
    assert _service(runner)._orchestra_handoff_possible() and runner.handoff
    assert not _service(_Runner(running=True))._orchestra_handoff_possible()
    assert not _service(_Runner(), method="zapret2_mode")._orchestra_handoff_possible()


def test_after_the_new_engine_starts_the_old_one_stops_by_pid_and_browsers_keep_their_connections():
    runner = _Runner(pid=4242)
    runner.handoff = True
    with (
        patch("winws_runtime.runtime.system_ops.stop_previous_engines_runtime") as stop_previous,
        patch("winws_runtime.runtime.system_ops.stop_moved_engines_runtime") as stop_moved,
        patch("winws_runtime.runtime.process_probe.moved_engine_paths", return_value=[]),
        patch("winws_runtime.runtime.stale_connections.reset_browser_connections") as reset,
    ):
        assert _service(runner)._start_orchestra()
    assert runner.started_with_handoff and not runner.handoff
    stop_previous.assert_called_once_with(4242)
    stop_moved.assert_not_called()
    reset.assert_not_called()


def test_a_leaving_driver_held_by_the_old_engine_is_let_go_before_the_second_try():
    runner, order = _Runner(), []
    runner.handoff = True

    def start() -> bool:
        order.append(("start", runner.handoff))
        runner.last_start_error, runner.last_exit_info = "код: 433", {"exit_code": 433}
        return len(order) > 1

    runner.start = start
    with (
        patch("winws_runtime.runtime.system_ops.stop_previous_engines_runtime", side_effect=lambda pid: order.append(("stop", pid))),
        patch("winws_runtime.runtime.system_ops.stop_moved_engines_runtime"),
        patch("winws_runtime.runtime.process_probe.moved_engine_paths", return_value=[]),
        patch("winws_runtime.runtime.stale_connections.reset_browser_connections"),
    ):
        assert _service(runner)._start_orchestra()
    assert order == [("start", True), ("stop", 0), ("start", False)]


def test_runtime_config_lets_the_new_engine_run_next_to_the_old_one(tmp_path):
    from orchestra.orchestra_runner import OrchestraRunner

    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner.build_config = lambda: SimpleNamespace(text="--wf-tcp-out=443\n--new\n")
    runner.last_config_problems = []
    runner.keep_debug_file = False
    runner.current_log_id = ""
    runner.user_lua_path = str(tmp_path)
    runner.runtime_config_path = str(tmp_path / "orchestra.txt")
    runner.handoff = True
    text = open(runner._write_runtime_config(), encoding="utf-8").read()
    assert text.endswith("--wf-dup-check=0\n")
    runner.handoff = False
    assert "wf-dup-check" not in open(runner._write_runtime_config(), encoding="utf-8").read()
