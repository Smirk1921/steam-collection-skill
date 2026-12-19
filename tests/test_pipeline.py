import errno
import html
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import fetch_library as fetcher
import metadata
import pytest
from build_collections import build
from conftest import game
from core import (
    COLS,
    HERE,
    LIB_COLS,
    OFFSET,
    PENDING,
    Error,
    atomic,
    config,
    csv_bytes,
    encode,
    read,
    rows,
)
from rules import Rules, matches, save_tables, tables


def test_sid64_and_conflicting_config(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setenv("STEAM_COLLECTION_CONFIG", str(path))
    for k in ("STEAM_ID32", "STEAM_ID64", "STEAM_PROXY", "STEAM_ROOT"):
        monkeypatch.delenv(k, raising=False)
    atomic(path, encode({"steamid64": str(OFFSET + 17)}))
    assert config()["steamid32"] == "17"
    for obj in (
        {"steamid32": "17", "steamid64": str(OFFSET + 18)},
        {"steamid32": "../x"},
        {"steamid32": "17", "steam_login_secure": "not-a-credential"},
        {"steamid32": "17", "proxy": "http://user:pass.invalid@localhost:1234"},
    ):
        atomic(path, encode(obj))
        with pytest.raises(Error):
            config()
    atomic(path, b"{")
    with pytest.raises(Error):
        config()


def test_atomic_cross_device_stops_without_fallback(tmp_path, monkeypatch):
    path = tmp_path / "inventory.csv"
    path.write_bytes(b"old")

    def fail(*args):
        raise OSError(errno.EXDEV, "cross-device")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(Error, match="STEAM_COLLECTION_HOME"):
        atomic(path, b"new")
    assert path.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [path]


def test_rule_invariants(w):
    data = read(w.rules)
    data["policy"]["mode"] = "strict"
    data["overrides"] = {
        "10": {
            "add": {"C": ["C09"]},
            "remove": {"C": ["C07"]},
            "verified": True,
            "evidence": "manual",
        }
    }
    rules = Rules(data)
    row = rules.classify(game(), {"type": "Game", "genres": ["1"]}, {})
    assert row["C_types"] == "C09" and row["A_status"] == "A04"
    assert (
        rules.classify(game("11", "false"), {"type": "game"}, {"a": "Action"})["是否确定"] == "否"
    )
    assert not matches("Portal", "Portals") and not matches("lose", "Loser/s")
    assert not matches("eidos", "kaleidoscube") and matches("传送门", "传送门第二部")
    for key, val in (
        ("A_status", ""),
        ("A_status", "A01;A02"),
        ("B_series", "C07"),
        ("C_types", "C00"),
    ):
        with pytest.raises(Error):
            rules.validate({**row, key: val})
    tool = rules.classify(game("11"), {"type": "Application", "genres": ["1"]}, {})
    assert not tool["A_status"] and tool["C_types"] == "C21;C22"
    with pytest.raises(Error):
        rules.validate({**tool, "A_status": "A01"})
    data["categories"].append(data["categories"][0])
    with pytest.raises(Error):
        Rules(data)


def test_guard_incomplete_tables(w):
    rules = Rules(read(w.rules))
    items = tables(w, rules)
    items[0].update({"是否确定": "否", "待确认原因": "review"})
    save_tables(w, rules, items, {}, w.snapshot())
    with pytest.raises(Error):
        build(w, 1, False)
    atomic(w.pending, csv_bytes([], PENDING))
    with pytest.raises(Error):
        build(w, 1, False)
    with pytest.raises(Error):
        save_tables(w, rules, [items[0], items[0]], {}, w.snapshot())


def test_vdf_and_profile(w):
    root = w.cloud.parents[4]
    apps = root / "steamapps"
    atomic(
        apps / "libraryfolders.vdf",
        ('"path" ' + json.dumps(str(root), ensure_ascii=False)).encode(),
    )
    atomic(apps / "appmanifest_22.acf", b'"appid" "22"')
    assert fetcher.scan_installed(root) == {"22"}
    account = str(OFFSET + 17)
    data = [{"appid": 10, "name": "Portal"}, {"appid": 20, "name": "Other", "family_shared": True}]
    page = json.dumps({"data": data, "queryKey": ["OwnedGames", account]})
    assert fetcher.profile("https://steamcommunity.com/id/test/games/", page, account) == {
        "10": "Portal"
    }
    assert fetcher.parse_games(json.dumps(page)) == {"10": "Portal"}
    encoded = html.escape(page)
    assert fetcher.profile("https://steamcommunity.com/id/test/games/", encoded, account) == {
        "10": "Portal"
    }
    other = str(OFFSET + 18)
    with pytest.raises(Error):
        fetcher.profile(f"https://steamcommunity.com/profiles/{other}/games/", encoded, other)
    assert fetcher.parse_games("var rgGames = " + json.dumps(data) + ";") == {"10": "Portal"}
    with pytest.raises(Error):
        fetcher.profile("https://steamcommunity.com/id/test/games/", page, str(OFFSET + 18))
    with pytest.raises(Error):
        fetcher.profile(
            "https://steamcommunity.com/id/test/games/",
            "var rgGames = " + json.dumps(data) + ";",
            account,
        )


def test_cache_status_and_refresh(w, monkeypatch):
    now = int(time.time())
    for status, age, expected in (
        ("ok", 100, True),
        ("ok", 31 * 86400, False),
        ("missing", 100, True),
        ("missing", 3601, False),
        ("transient_error", 1, False),
    ):
        assert (
            metadata.fresh(
                {"schema": 2, "status": status, "source": "url", "fetched_at": now - age},
                "url",
                30,
                now,
            )
            == expected
        )
    atomic(
        w.tags,
        encode(
            {"schema": 2, "source": metadata.TAGS, "fetched_at": now, "status": "ok", "names": {}}
        ),
    )
    atomic(w.cache, encode({"10": {"_http": 403}}))
    monkeypatch.setattr(metadata, "get", lambda *args: SimpleNamespace(status_code=403))
    with pytest.raises(Error):
        metadata.fetch(w, ["10"])
    assert read(w.cache)["10"]["status"] == "transient_error"
    monkeypatch.setattr(
        metadata,
        "get",
        lambda *args: SimpleNamespace(
            status_code=200,
            json=lambda: {"data": {"10": {"common": {"type": "game", "genres": {"0": "1"}}}}},
        ),
    )
    metadata.fetch(w, ["10"])
    assert read(w.cache)["10"]["status"] == "ok"


def test_retry_after(monkeypatch):
    calls = []
    replies = iter(
        [
            SimpleNamespace(status_code=429, headers={"Retry-After": "4"}),
            SimpleNamespace(status_code=200),
        ]
    )
    monkeypatch.setattr(metadata.requests.Session, "get", lambda *a, **kw: next(replies))
    monkeypatch.setattr(metadata.time, "sleep", calls.append)
    assert metadata.get("https://example.invalid").status_code == 200
    assert calls == [4]


def test_cli_offline(w, tmp_path):
    path = tmp_path / "config.json"
    atomic(path, encode(w.cfg))
    env = {k: v for k, v in os.environ.items() if not k.startswith("STEAM_")}
    env.update(
        {
            "STEAM_COLLECTION_CONFIG": str(path),
            "STEAM_COLLECTION_HOME": str(w.base.parent),
            "PYTHONUTF8": "1",
        }
    )

    def call(*args, ok=True):
        r = subprocess.run(
            [sys.executable, "-B", "-O", str(HERE / args[0]), *args[1:]],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            timeout=20,
        )
        assert (r.returncode == 0) == ok, r.stdout + r.stderr

    snap = w.snapshot()
    for name in (
        "build_collections",
        "review_tools",
        "write_steam",
        "incremental",
        "classify",
        "fetch_library",
    ):
        call(name + ".py", "--help")
    assert snap == w.snapshot()
    call("classify.py", "validate")
    call("build_collections.py")
    call("write_steam.py", "--dry-run")
    call("write_steam.py", "--force", ok=False)
    call("write_steam.py", "apply", ok=False)
    call("write_steam.py", ok=False)
    bad = rows(w.table)
    bad[0]["C_types"] = "C00"
    atomic(w.table, csv_bytes(bad, COLS))
    call("classify.py", "validate", ok=False)
    call("build_collections.py", ok=False)
    atomic(w.lib, csv_bytes([game(), game()], LIB_COLS))
    call("incremental.py", "detect", ok=False)
