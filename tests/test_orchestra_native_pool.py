"""Пул нативного оркестратора из каталогов готовых стратегий (src/orchestra/native_pool.py)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from orchestra.native_pool import build_native_config, catalog_pool, lua_arg_value
from profile.strategy_catalog import _parse_catalog_file
from profile.winws2_preset_source import WINWS2_LUA_INIT_LINES

CATALOGS = Path(__file__).resolve().parents[1] / "src" / "system" / "strategy_catalogs" / "winws2"


@dataclass(frozen=True)
class Entry:
    strategy_id: str
    args: str
    label: str = ""
    is_composite: bool = False


@dataclass(frozen=True)
class Fake:
    name: str
    value: str

    def blob_line(self) -> str:
        return f"--blob={self.name}:{self.value}"


@dataclass(frozen=True)
class Fakes:
    entries: dict


def _fakes(*names: str):
    return lambda: Fakes({name: Fake(name, f"@bin/{name}.bin") for name in names})


def _no_blob_problem(_desyncs):
    return ""


def _engine_lua_args(word: str) -> list[str]:
    """Как nfqws.c parse_lua_call делит значение --lua-desync: по ':' кроме экранированного."""
    parts, cur, i = [], "", 0
    while i < len(word):
        if word[i] == "\\" and word[i + 1:i + 2] == ":":
            cur += ":"
            i += 2
            continue
        if word[i] == ":":
            parts.append(cur)
            cur = ""
        else:
            cur += word[i]
        i += 1
    parts.append(cur)
    return parts


def test_pool_order_is_tiers_then_catalog_order():
    entries = [
        Entry("exp1", "--lua-desync=fake:blob=a", "experimental"),
        Entry("stock1", "--lua-desync=multisplit:pos=1", "stock"),
        Entry("rec1", "--lua-desync=multisplit:pos=2", "recommended"),
        Entry("plain", "--lua-desync=multisplit:pos=3"),
        Entry("stable1", "--lua-desync=multisplit:pos=4", "stable"),
        Entry("game1", "--lua-desync=multisplit:pos=5", "game"),
        Entry("rec2", "--lua-desync=multisplit:pos=6", "recommended"),
    ]
    pool, skipped = catalog_pool("tls", entries, _no_blob_problem)
    assert [(s.strategy_id, s.tier) for s in pool] == [
        ("rec1", "r"), ("rec2", "r"), ("stable1", "s"),
        ("stock1", "k"), ("plain", "k"), ("game1", "k"), ("exp1", "e"),
    ]
    assert skipped == []


def test_caution_composite_and_duplicates_stay_out():
    entries = [
        Entry("danger", "--lua-desync=fake:blob=x", "caution"),
        Entry("two_branches", "--payload=tls_client_hello\n--lua-desync=fake\n--payload=http_req\n--lua-desync=split", "", True),
        Entry("copy_low", "--lua-desync=multisplit:pos=1", "experimental"),
        Entry("copy_high", "--lua-desync=multisplit:pos=1", "recommended"),
    ]
    pool, skipped = catalog_pool("tls", entries, _no_blob_problem)
    assert [s.strategy_id for s in pool] == ["copy_high"]
    reasons = {s.strategy_id: s.reason for s in skipped}
    assert reasons["danger"] == "caution"
    assert reasons["two_branches"].startswith("составная")
    # the copy with the higher tier is the one that stays
    assert reasons["copy_low"] == "повтор copy_high"


def test_strategy_line_tags_every_instance_and_drops_old_tags():
    pool, _ = catalog_pool("tls", [Entry("syn", "--lua-desync=send:repeats=2:strategy=7 --lua-desync=syndata:blob=tls7", "recommended")], _no_blob_problem)
    assert pool[0].line() == (
        "--lua-desync=send:repeats=2:strategy=syn:stier=r --lua-desync=syndata:blob=tls7:strategy=syn:stier=r"
    )


@pytest.mark.parametrize(
    "value",
    ["C:\\Zapret\\user\\orchestra.sqlite", "C:/Program Files/Zapret/ev $x `y` \"q\".jsonl", "\\\\.\\pipe\\winws2_orchestra", "plain.txt"],
)
def test_lua_arg_value_survives_the_config_file_and_the_engine(value):
    import shlex

    encoded = lua_arg_value(value)
    # the @file splitter of winnative/args.c keeps everything inside '...' as it is, like the shell
    word = shlex.split(f"--lua-desync=orchestra:key=tls:db={encoded}:nld=3", posix=True)
    assert len(word) == 1
    args = _engine_lua_args(word[0][len("--lua-desync="):])
    assert args == ["orchestra", "key=tls", "db=" + value.replace("\\", "/"), "nld=3"]


@pytest.mark.parametrize("value", ["C:/a,b.sqlite", "C:/it's.sqlite"])
def test_lua_arg_value_refuses_what_it_cannot_carry(value):
    with pytest.raises(ValueError):
        lua_arg_value(value)


TEMPLATE = """# header
--wf-tcp-out=80,443
--lua-init=@lua/zapret-lib.lua
--lua-init=@lua/combined-detector.lua
--blob=tls_google:@bin/tls_clienthello_www_google_com.bin
--debug=1

# tls
--filter-tcp=443
--out-range=-d10
--lua-desync=circular_quality:key=tls:fails=1:nld=3:lock_successes=3
--lua-desync=old:strategy=1

--new
--filter-udp=443
--lua-desync=circular_quality:key=quic:udp_fail_out=3:udp_in=1:nld=3
--payload=quic_initial
--lua-desync=old_quic

--new
--filter-tcp=80
--lua-desync=circular_quality:key=http:nld=3
--payload=http_req
--lua-desync=old_http

--new
--filter-udp=50000-65535
--lua-desync=circular_quality:key=discord:nld=3
--payload=discord_ip_discovery

--new
--filter-udp=1-65535
--lua-desync=circular_quality:key=unknown:nld=3
--payload=all
--lua-desync=fake:blob=quic_google:payload=all:strategy=1
--lua-desync=fake:blob=quic_google:payload=all:repeats=2:strategy=2
--lua-desync=fake:blob=quic_google:payload=all:repeats=2:strategy=9
--lua-desync=send:repeats=2 --lua-desync=drop:strategy=3
"""


def _build(catalogs, fakes=None, **kw):
    return build_native_config(
        TEMPLATE, catalogs, fakes or _fakes("tls_new", "quic_google"), events="\\\\.\\pipe\\orch", db="C:/Z/orchestra.sqlite", **kw,
    )


def test_native_config_profiles_lua_init_and_blobs():
    cfg = _build({
        "tcp": {"a": Entry("a", "--lua-desync=fake:blob=tls_new", "recommended"), "b": Entry("b", "--lua-desync=fake:blob=tls_google")},
        "udp": {"q": Entry("q", "--lua-desync=fake:blob=quic_google:repeats=6", "stable")},
    })
    lines = cfg.text.splitlines()
    assert "--debug=1" not in lines and not any(line.startswith("#") for line in lines)
    # the standard preset block plus the stub, where the first --lua-init was; old orchestrator lua is gone
    inits = [line for line in lines if line.startswith("--lua-init=")]
    assert inits == [*WINWS2_LUA_INIT_LINES, "--lua-init=orchestra=function()end"]
    assert lines.index(inits[0]) == 1
    # orchestra replaces circular_quality, with the args the engine understands
    assert "--lua-desync=orchestra:key=tls:nld=3:events=//./pipe/orch:db='C\\:/Z/orchestra.sqlite'" in lines
    assert any(line.startswith("--lua-desync=orchestra:key=quic:nld=3:udp_out=3:udp_in=1:") for line in lines)
    assert not any("circular" in line or "old" in line for line in lines)
    # strategies from the catalog, recommended first, right after the profile lines
    tls = lines.index("--lua-desync=fake:blob=tls_new:strategy=a:stier=r")
    assert lines[tls + 1] == "--lua-desync=fake:blob=tls_google:strategy=b:stier=k"
    assert lines[tls - 1].startswith("--lua-desync=orchestra:key=tls")
    quic = lines.index("--payload=quic_initial")
    assert lines[quic + 1] == "--lua-desync=fake:blob=quic_google:repeats=6:strategy=q:stier=s"
    # a fake the template does not declare comes from the registry, once, after the declared ones
    assert lines.count("--blob=tls_new:@bin/tls_new.bin") == 1
    assert lines.index("--blob=tls_new:@bin/tls_new.bin") > lines.index("--blob=tls_google:@bin/tls_clienthello_www_google_com.bin")
    assert lines.count("--blob=quic_google:@bin/quic_google.bin") == 1
    assert [s.strategy_id for s in cfg.pools["tls"]] == ["a", "b"]
    assert cfg.problems() == ()


def test_profile_without_catalog_keeps_template_strategies_with_stable_ids():
    cfg = _build({})
    unknown = cfg.pools["unknown"]
    # readable : what the strategy does, plus a short content hash
    assert len(unknown) == 3 and all(re.fullmatch(r"[a-z0-9_+\-]+_[0-9a-f]{4}", s.strategy_id) for s in unknown)
    assert unknown[0].strategy_id.startswith("fake-quic_google")
    # the same strategy twice (tags differ only) is one strategy
    # the id is the content, not the position : reordering the template keeps what was learned
    swapped = TEMPLATE.replace(
        "--lua-desync=fake:blob=quic_google:payload=all:strategy=1\n--lua-desync=fake:blob=quic_google:payload=all:repeats=2:strategy=2",
        "--lua-desync=fake:blob=quic_google:payload=all:repeats=2:strategy=2\n--lua-desync=fake:blob=quic_google:payload=all:strategy=1",
    )
    again = build_native_config(swapped, {}, _fakes("quic_google"))
    assert {s.strategy_id for s in again.pools["unknown"]} == {s.strategy_id for s in unknown}
    assert any(line.endswith(":strategy=%s:stier=k" % unknown[2].strategy_id) and " --lua-desync=drop:" in line for line in cfg.text.splitlines())


def test_unknown_fake_keeps_the_strategy_out_and_is_reported():
    cfg = _build({"tcp": {"a": Entry("a", "--lua-desync=fake:blob=nowhere"), "b": Entry("b", "--lua-desync=multisplit")}})
    assert [s.strategy_id for s in cfg.pools["tls"]] == ["b"]
    assert [(p.pool, p.strategy_id) for p in cfg.problems()] == [("tls", "a")]
    assert "nowhere" in cfg.problems()[0].reason


def test_real_catalogs_build_a_pool():
    catalogs = {path.stem: _parse_catalog_file(path, path.stem) for path in sorted(CATALOGS.glob("*.txt"))}
    names: set[str] = set()

    class AnyFakes:
        @property
        def entries(self):
            return {name: Fake(name, f"@bin/{name}.bin") for name in names}

    # every name a strategy references is "in the registry" here : the real registry is checked at release
    from profile.preset_blob_declarations import required_blob_names

    for catalog in catalogs.values():
        for entry in catalog.values():
            names |= required_blob_names(entry.args.splitlines())
    cfg = _build(catalogs, fakes=lambda: AnyFakes())
    assert cfg.problems() == ()
    for key, catalog in (("tls", "tcp"), ("http", "http80"), ("quic", "udp"), ("discord", "voice")):
        pool = cfg.pools[key]
        expected = {e.strategy_id for e in catalogs[catalog].values() if e.label != "caution" and not e.is_composite}
        kept = {s.strategy_id for s in pool}
        dropped = {s.strategy_id for s in cfg.skipped if s.pool == key and s.reason.startswith("повтор")}
        assert kept | dropped == expected
        assert len(kept) == len(pool) > 10
        tiers = [s.tier for s in pool]
        assert tiers == sorted(tiers, key="rske".index)


def test_program_rule_goes_before_the_first_profile():
    # owner 2026-12-17: the «Программы» rule of presets for the orchestrator mode too
    from orchestra.native_pool import program_rule_lines

    assert program_rule_lines("off", ["steam.exe"]) == ([], [])
    assert program_rule_lines("skip", []) == ([], [])
    cfg = _build({}, program_rule=("skip", ("steam.exe", "qbittorrent.exe")))
    lines = cfg.text.splitlines()
    decl = lines.index("--applist=zg_skip:steam.exe,qbittorrent.exe")
    rule = lines.index("--filter-applist=zg_skip")
    first = lines.index("--filter-tcp=443")
    # the list is declared in the global part, the rule profile ends with --new before the first real profile
    assert decl < rule < first and lines[first - 1] == "--new"
    assert all(not line.startswith("--blob=") and not line.startswith("--lua-init=") for line in lines[decl + 1:])
    only = _build({}, program_rule=("only", ("tankix.exe",))).text.splitlines()
    assert "--filter-applist-neg" in only and "--filter-app-status=unknown" in only
    assert only.index("--filter-app-status=unknown") < only.index("--filter-tcp=443")


def test_voice_profiles_match_any_port():
    """Discord voice and STUN are recognised by the packet, not by a port (like the builtin presets'
    «--filter-l7=stun,discord»). Owner 2026-12-18: the Discord call hung on «Проверка маршрута» — with
    --filter-udp=50000-65535 a call on another port matched no profile at all: recognised as discord it
    did not fit the catch-all «unknown» either, so it went without bypass and without a line in the log."""
    import pytest

    template = Path(__file__).resolve().parents[1].parent / "private_zapretgui" / "dist" / "lua" / "circular-config.txt"
    if not template.exists():
        pytest.skip("the private build tree is not next to this one")
    profiles = template.read_text(encoding="utf-8").split("\n--new\n")
    voice = [p for p in profiles if any(line.startswith("--filter-l7=") and ("discord" in line or "stun" in line) for line in p.splitlines())]
    assert len(voice) == 2
    for profile in voice:
        assert not any(line.startswith("--filter-udp=") for line in profile.splitlines()), profile[:200]


def test_stun_pool_has_the_voice_strategies():
    """A call in a browser (Discord in Chromium, WebRTC) starts with STUN, not with Discord's IP discovery.
    Owner 2026-12-18: the call hung on «Проверка маршрута» with no stun or discord line in the log — the
    STUN profile of the template had no strategies, so the orchestrator had nothing to choose and the
    packets went without bypass. STUN takes the voice catalog, like «--filter-l7=stun,discord» presets."""
    import pytest
    from profile.preset_blob_declarations import required_blob_names

    template = Path(__file__).resolve().parents[1].parent / "private_zapretgui" / "dist" / "lua" / "circular-config.txt"
    if not template.exists():
        pytest.skip("the private build tree is not next to this one")
    catalogs = {path.stem: _parse_catalog_file(path, path.stem) for path in sorted(CATALOGS.glob("*.txt"))}
    names: set[str] = set()
    for catalog in catalogs.values():
        for entry in catalog.values():
            names |= required_blob_names(entry.args.splitlines())

    class AnyFakes:
        @property
        def entries(self):
            return {name: Fake(name, f"@bin/{name}.bin") for name in names}

    cfg = build_native_config(template.read_text(encoding="utf-8"), catalogs, lambda: AnyFakes(), events="e", db="d")
    stun = [s.strategy_id for s in cfg.pools["stun"]]
    assert len(stun) > 10 and stun == [s.strategy_id for s in cfg.pools["discord"]]


def test_dns_profile_gets_the_drop_of_forged_answers():
    """Owner 2026-12-18: 1.1.1.1 and 8.8.8.8 answered ru.euronews.com with NXDOMAIN at once, the router with
    its addresses; Windows took the first answer. The engine throws such answers away with a lone «drop» of the
    DNS pool, on DNS answers only, and never chooses it as a strategy (winws2 orch_engine dns_packet)."""
    from orchestra.native_pool import DNS_FORGED_DROP_LINES, build_native_config

    template = TEMPLATE + "--new\n--filter-l7=dns\n--filter-udp=53\n--lua-desync=circular:key=dns\n--payload=dns_query\n"
    cfg = build_native_config(template, {}, None)
    lines = cfg.text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("--lua-desync=orchestra:key=dns"))
    tail = lines[start:start + 4]
    assert list(DNS_FORGED_DROP_LINES) == tail[-2:]
    assert tail[-2] == "--payload=dns_response"
    assert tail[-1].startswith("--lua-desync=drop:") and "strategy=dns_forged_drop" in tail[-1]
    # other profiles do not get it
    assert sum(line.startswith("--lua-desync=drop:") and "dns_forged_drop" in line for line in lines) == 1


def test_fake_without_a_blob_stays_out_of_the_pool_and_is_reported():
    """«LUA ERROR: fake: 'blob' arg required» on every packet (owner's template 2026-12-18, fake-r6-all_0f01)."""
    template = TEMPLATE.replace(
        "--lua-desync=fake:blob=quic_google:payload=all:strategy=1",
        "--lua-desync=fake:blob=quic_google:payload=all:strategy=1\n--lua-desync=fake:repeats=6:payload=all:strategy=9",
    )
    assert template != TEMPLATE
    cfg = build_native_config(template, {}, _fakes("quic_google"))
    assert all("blob=" in s.desyncs[0] for s in cfg.pools["unknown"] if s.desyncs[0].startswith("fake"))
    assert any("без blob=" in p.reason for p in cfg.problems())
    catalog = _build({"tcp": {"a": Entry("a", "--lua-desync=fake:repeats=6"), "b": Entry("b", "--lua-desync=multisplit")}})
    assert [s.strategy_id for s in catalog.pools["tls"]] == ["b"]


def test_numbers_of_the_old_orchestrator_do_not_shift():
    """The last Stable with the old orchestrator (22.0.0.1) remembers strategies by their place in the template.
    A strategy put first into the UDP pool on 2026-12-20 moved every number below it by one, so a site locked by
    the person went to the neighbour strategy. A line added to the template later belongs to
    native_migration._ADDED_LATER. The digests are those of the template shipped with 22.0.0.1."""
    import hashlib

    from orchestra.native_migration import number_to_id_map, old_numbers

    template = Path(__file__).resolve().parents[1].parent / "private_zapretgui" / "dist" / "lua" / "circular-config.txt"
    if not template.exists():
        pytest.skip("the private build tree is not next to this one")
    text = template.read_text(encoding="utf-8")
    numbers = old_numbers(text)
    for key in ("quic", "unknown"):  # number 28 got its missing blob later, the strategy is the same
        numbers[key].pop(28)
    digests = {
        key: (len(numbers[key]), hashlib.sha256(repr(sorted(numbers[key].items())).encode()).hexdigest()[:16])
        for key in ("discord", "http", "quic", "tls", "unknown")
    }
    assert digests == {
        "discord": (22, "325cdd9048ca9ddf"),
        "http": (238, "db5aa170a637143b"),
        "quic": (67, "9d62a987c29e330e"),
        "tls": (267, "2bd808240619cd89"),
        "unknown": (66, "7db260f910039365"),
    }

    catalogs = {path.stem: _parse_catalog_file(path, path.stem) for path in sorted(CATALOGS.glob("*.txt"))}
    pools = build_native_config(text, catalogs, lambda: None, events="e", db="d").pools
    ids = number_to_id_map(text, pools)
    by_id = {s.strategy_id: s.desyncs for s in pools["unknown"]}
    assert ids["unknown"] and all(by_id[sid] == old_numbers(text)["unknown"][n] for n, sid in ids["unknown"].items())


def test_knowledge_of_the_last_stable_goes_to_its_own_pools_only(monkeypatch, tmp_path):
    """Upgrade of 22.0.0.1 on win10, 2026-12-29: the settings answer an unknown pool with «tls», so every lock of a site was
    also written into «TCP on other ports», where the same number is another strategy."""
    from types import SimpleNamespace

    import settings.store as store
    from orchestra import native_migration

    template = Path(__file__).resolve().parents[1].parent / "private_zapretgui" / "dist" / "lua" / "circular-config.txt"
    if not template.exists():
        pytest.skip("the private build tree is not next to this one")
    known = {"tls", "http", "quic", "discord", "wireguard", "mtproto", "dns", "stun", "unknown"}
    locks = {"tls": {"one.example.org": 5}, "unknown": {"198.51.101.0/24": 5}}
    blocks = {"unknown": {"198.51.101.0/24": [6]}}

    def pool(key):
        return key if key in known else "tls"

    saved = {}
    monkeypatch.setattr(store, "get_orchestra_settings", lambda: {})
    monkeypatch.setattr(store, "set_orchestra_settings", saved.update)
    monkeypatch.setattr(store, "get_orchestra_history", lambda: {})
    monkeypatch.setattr(store, "get_orchestra_locked_map", lambda key: locks.get(pool(key), {}))
    monkeypatch.setattr(store, "get_orchestra_user_locked", lambda key: list(locks.get(pool(key), {})))
    monkeypatch.setattr(store, "get_orchestra_user_blocked", lambda key: blocks.get(pool(key), {}))
    catalogs = {path.stem: _parse_catalog_file(path, path.stem) for path in sorted(CATALOGS.glob("*.txt"))}
    pools = build_native_config(template.read_text(encoding="utf-8"), catalogs, lambda: None, events="e", db="d").pools
    written = []
    runner = SimpleNamespace(
        config_path=str(template),
        store=SimpleNamespace(is_empty=lambda: True, _write=lambda *statements: written.extend(statements)),
        build_config=lambda write_files: SimpleNamespace(pools=pools),
    )
    native_migration.migrate_old_settings(runner)
    rows = [args[:3] for _sql, args in written]
    assert {row[0] for row in rows} == {"tls", "unknown"} and saved == {"native_migrated": True}
    assert ("unknown", "198.51.101.0/24", "fake-quic_google-r4-all_c912") in rows
    assert ("unknown", "198.51.101.0/24", "fake-quic_google-r6-all_6acb") in rows
