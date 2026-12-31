"""A silent profile of Hosts is replaced by one that works for this person; the choice stays (owner 31.12.2026, hosts.profile_health)."""

from __future__ import annotations

import pytest

from hosts import profile_health as health
from hosts.profile_health import OK, SILENT

RELAYS = {"1.1.1.1", "2.2.2.2", "3.3.3.3"}
ROWS = {"malw": [("chatgpt.com", "1.1.1.1"), ("openai.com", "1.1.1.1")], "geo": [("chatgpt.com", "2.2.2.2"), ("openai.com", "2.2.2.2")],
        "ai": [("chatgpt.com", "3.3.3.3")], "plain": [("chatgpt.com", "104.18.1.1")]}


@pytest.fixture
def store(monkeypatch):
    kept: dict = {}
    monkeypatch.setattr("settings.store.get_hosts_health", lambda: dict(kept))
    monkeypatch.setattr("settings.store.set_hosts_health", lambda value: (kept.clear(), kept.update(value)))
    events = []
    monkeypatch.setattr("reports.features.hosts_spare_profile", lambda name, chosen, acting, *, working: events.append((chosen, acting, working)))
    return events


def _look(alive: set[str], fresh=None):
    return health.examine({"ChatGPT": "malw"}, rows_of=lambda _name, profile: ROWS[profile], profiles=list(ROWS), relays=RELAYS,
                          ask=lambda profile, host: (fresh or {}).get(profile), alive=lambda address, _host: address in alive)


def test_every_profile_gets_its_verdict_and_one_without_a_relay_is_left_out():
    assert _look({"2.2.2.2"}) == {"ChatGPT": {"malw": SILENT, "geo": OK, "ai": SILENT}}


def test_a_relay_the_server_moved_to_counts_and_the_closed_site_itself_does_not():
    assert _look({"9.9.9.9"}, {"malw": ["9.9.9.9"]})["ChatGPT"]["malw"] == OK, "новый посредник: на него ведут оба имени"
    assert _look({"104.18.1.1"}, {"ai": ["104.18.1.1"]})["ChatGPT"]["ai"] == SILENT, "сам сайт отвечает и закрытым для России"


def test_the_silent_choice_is_replaced_and_comes_back_after_two_answers(store):
    chosen = {"ChatGPT": "malw", "YouTube": "hosts"}
    assert health.settle(chosen, _look({"2.2.2.2", "3.3.3.3"})) == {"ChatGPT"}
    assert health.acting_selection(chosen) == {"ChatGPT": "geo", "YouTube": "hosts"}
    assert health.settle(chosen, _look({"1.1.1.1", "2.2.2.2"})) == set(), "один ответ — ещё не возврат"
    assert health.settle(chosen, _look({"1.1.1.1", "2.2.2.2"})) == {"ChatGPT"}
    assert health.acting_selection(chosen) == chosen
    assert store == [("malw", "geo", False), ("malw", "", True)]


def test_a_working_replacement_is_not_changed_for_another_and_a_dead_one_is(store):
    chosen = {"ChatGPT": "malw"}
    health.settle(chosen, _look({"3.3.3.3"}))
    assert health.settle(chosen, _look({"2.2.2.2", "3.3.3.3"})) == set()
    assert health.settle(chosen, _look({"2.2.2.2"})) == {"ChatGPT"} and health.acting_selection(chosen) == {"ChatGPT": "geo"}
    assert health.settle(chosen, _look({"1.1.1.1"})) == {"ChatGPT"}, "замена умерла, выбранный отвечает — ждать нечего"
    assert health.acting_selection(chosen) == chosen


def test_another_choice_of_the_person_forgets_the_replacement(store):
    health.settle({"ChatGPT": "malw"}, _look({"2.2.2.2"}))
    assert health.acting_selection({"ChatGPT": "ai"}) == {"ChatGPT": "ai"}
    health.settle({"ChatGPT": "ai"}, {})
    assert health.load() == {}


def test_nobody_answers_is_remembered_with_all_the_names(store):
    assert health.settle({"ChatGPT": "malw"}, _look(set())) == set()
    known = health.load()["ChatGPT"]
    assert known.acting == "" and set(known.verdicts.values()) == {SILENT} and len(known.verdicts) == 3


def test_a_click_on_a_silent_profile_turns_the_service_on_through_a_working_one(store, monkeypatch):
    from hosts import commands

    class Manager:
        stranded_services: list[str] = []
        last_status = "malw не отвечает"
        written: list[dict] = []

        def silent_relays(self):
            return ()

        def apply_service_dns_selections(self, selection, *, required):
            ok = selection["ChatGPT"] != "malw"
            self.stranded_services = [] if ok else ["ChatGPT"]
            self.written.append(dict(selection))
            return ok

    monkeypatch.setattr(commands, "check_addresses", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(commands, "_find_working_profiles", lambda *, recheck, force: health.settle(force, _look({"2.2.2.2"})))
    target = {"ChatGPT": "malw"}
    success, message, refused = commands._write_selection(Manager(), target, {}, ("ChatGPT",))
    assert success and refused == () and Manager.written[-1] == {"ChatGPT": "geo"}
    assert target == {"ChatGPT": "malw"}, "выбор человека остаётся его выбором"
    assert "пока работает через" in message and "не отвечает" in message


def test_the_page_knows_through_what_a_service_works():
    from hosts.page_snapshot import build_page_snapshot

    name = "ChatGPT & Sora (OpenAI)"
    common = {"hosts_text": "", "hosts_path": "hosts", "hosts_exists": True, "readable": False, "read_only": False, "ipv6_available": False}
    chosen, spare = build_page_snapshot(**common).service(name).profiles[:2]
    known = {name: health.ServiceHealth(chosen, spare, 1.0, 0, {chosen: SILENT, spare: OK})}
    entry = build_page_snapshot(**common, saved_selection={name: chosen}, health=known).service(name)
    assert (entry.current, entry.acting) == (chosen, spare) and entry.verdicts[chosen] == SILENT
    other = build_page_snapshot(**common, saved_selection={name: spare}, health=known).service(name)
    assert (other.current, other.acting, other.verdicts) == (spare, "", {}), "запись была о другом выборе"
