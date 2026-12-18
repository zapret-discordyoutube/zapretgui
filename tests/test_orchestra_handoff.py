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
