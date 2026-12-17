"""Страницы оркестратора с id стратегий (строки) вместо номеров: то, что падало после перехода."""

from __future__ import annotations

from types import SimpleNamespace


def test_managed_list_worker_keeps_string_ids():
    from orchestra.managed_lists_workers import OrchestraManagedActionWorker

    seen = {}
    worker = OrchestraManagedActionWorker(
        1,
        lambda: None,
        add_strategy=lambda **kw: seen.update(kw) or SimpleNamespace(changed=True, restarted=False, count=0),
        is_blocked_strategy=lambda **kw: seen.setdefault("checked", kw) and False,
        current_strategy=lambda **kw: "",
        action="locked_add",
        domain="Example.org",
        strategy="fakemultisplit_midsld",
        askey="quic",
    )
    assert worker._strategy == "fakemultisplit_midsld"
    worker.run()
    assert seen["checked"]["askey"] == "quic"
    assert seen["strategy"] == "fakemultisplit_midsld" and seen["domain"] == "example.org"


def test_log_context_worker_keeps_string_ids():
    from orchestra.page_workers import OrchestraLogContextActionWorker

    worker = OrchestraLogContextActionWorker(1, action="lock", domain="a.com", strategy="split_2", protocol="tls", run_action=lambda **kw: None)
    assert worker._strategy == "split_2"


def test_context_menu_offers_strategy_actions_for_ids():
    import orchestra.page_runtime as runtime

    plan = runtime.build_context_menu_plan(
        domain="a.com", strategy="split_2", is_blocked=False, copy_label="c",
        lock_label="l", block_label="b", unblock_label="u", whitelist_label="w",
    )
    assert [a.action_id for a in plan.actions] == ["copy", "lock", "block", "whitelist"]
    plan = runtime.build_context_menu_plan(
        domain="a.com", strategy="", is_blocked=False, copy_label="c",
        lock_label="l", block_label="b", unblock_label="u", whitelist_label="w",
    )
    assert [a.action_id for a in plan.actions] == ["copy", "whitelist"]


def test_picker_drops_an_id_of_another_pool(qapp=None):
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from orchestra.ui.strategy_picker import StrategyPicker

    picker = StrategyPicker()
    picker.set_strategies([("tls_a", "A"), ("tls_b", "B")])
    picker.setValue("tls_b")
    assert picker.value() == "tls_b"
    picker.set_strategies([("quic_a", "QA"), ("tls_b", "B")])
    assert picker.value() == "tls_b"
    picker.set_strategies([("quic_x", "QX")])
    assert picker.value() == "quic_x"
    picker.deleteLater()
    assert app is not None


def test_lock_labels_name_the_real_pool(tmp_path):
    from orchestra.native_lists import learned_data
    from orchestra.native_store import OrchestraStore
    from orchestra.ratings_workflow import OrchestraRatingsState, build_orchestra_ratings_render_plan

    store = OrchestraStore(str(tmp_path / "o.sqlite"))
    store._write(
        ("INSERT INTO host_lock VALUES('mtproto', 't.me', 'm1', 1)", ()),
        ("INSERT INTO host_stat VALUES('mtproto', 't.me', 'm1', 3, 0, 1)", ()),
    )
    data = learned_data(store)
    state = OrchestraRatingsState(no_runner=False, history=data["history"], lock_pools=data["lock_pools"])
    plan = build_orchestra_ratings_render_plan(state=state, filter_text="", tr_fn=lambda k, d, **kw: d.format(**kw))
    assert "[MTPROTO LOCK]" in plan.history_text and "UDP" not in plan.history_text
