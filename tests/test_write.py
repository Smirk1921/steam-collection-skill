import build_collections as build
import pytest
import write_steam as writer
from conftest import entry
from core import Error, atomic, cid, encode, read, sha, target


@pytest.fixture
def ready(w, monkeypatch):
    build.run(w, type("Opts", (), {"keep_removed": False}))
    monkeypatch.setattr(writer, "steam_running", lambda: False)
    return w


def test_apply_restore_and_idempotent(ready):
    w = ready
    before = w.cloud.read_bytes()
    initial = read(w.cloud)
    digest = writer.preview(w)
    assert target(w.cfg) == w.cloud and before == w.cloud.read_bytes()
    writer.apply(w, digest)
    updated = read(w.cloud)
    assert updated[: len(initial)] == initial and len(updated) > len(initial)
    receipt = read(w.four / "last_write.json")
    first, second = writer.backups(w, w.cloud, receipt["id"])
    assert (first / "original.json").read_bytes() == second.read_bytes() == before
    with pytest.raises(Error):
        writer.apply(w, digest)
    digest = writer.preview(w)
    writer.apply(w, digest)
    assert read(w.four / "last_write.json") == receipt
    digest = writer.preview(w, restore=receipt["id"])
    writer.apply(w, digest)
    assert w.cloud.read_bytes() == before
    assert read(w.four / "last_write.json")["id"] != receipt["id"]


@pytest.mark.parametrize("running", [True, None])
def test_guard(ready, monkeypatch, running):
    monkeypatch.setattr(writer, "steam_running", lambda: running)
    w = ready
    before = w.cloud.read_bytes()
    with pytest.raises(Error):
        writer.apply(w, writer.preview(w))
    assert w.cloud.read_bytes() == before and not (w.four / "backup").exists()


@pytest.mark.parametrize(
    "change", ["cloud", "rules", "table", "payload", "collection_defs", "plan", "salt", "account"]
)
def test_reject_drift(ready, change):
    w = ready
    digest = writer.preview(w)
    paths = {
        "cloud": w.cloud,
        "rules": w.rules,
        "table": w.table,
        "payload": w.four / "steam_collections.json",
        "collection_defs": w.four / "collection_definitions.json",
        "plan": w.four / "plans" / (digest + ".json"),
    }
    if change in paths:
        p = paths[change]
        atomic(p, p.read_bytes() + b"\n")
    elif change == "salt":
        w.cfg["collection_id_salt"] = "different"
    else:
        w.cfg["steamid32"] = "23"
    before = w.cloud.read_bytes()
    with pytest.raises((Error, OSError)):
        writer.apply(w, digest)
    assert w.cloud.read_bytes() == before


def test_live_removal_and_dynamic_collision(ready):
    w = ready
    ident = cid("A02", w.cfg)
    atomic(w.cloud, encode([entry(ident, [10, 30])]))
    with pytest.raises(Error):
        writer.preview(w)
    assert writer.preview(w, replace_a=True)
    atomic(w.cloud, encode([entry(ident, [10], filterSpec={})]))
    with pytest.raises(Error):
        writer.preview(w, replace_a=True)


def test_manual_removal_before_plan(ready):
    w = ready
    atomic(w.cloud, encode([entry(cid("A02", w.cfg), [])]))
    with pytest.raises(Error):
        writer.preview(w)


def test_tombstone_successor(ready):
    w = ready
    name = "A02 状态-计划玩"
    k = "user-collections." + cid("A02", w.cfg)
    tomb = [k, {"key": k, "is_deleted": True}]
    replacement = entry("uc-successor", [10], name=name)
    atomic(w.cloud, encode([tomb, replacement]))
    with pytest.raises(Error):
        writer.preview(w)
    assert build.live_a(w, build.Rules(read(w.rules)), w.cloud) == {"10": "A02"}
    writer.apply(w, writer.preview(w, adopt=True))
    assert read(w.cloud)[:2] == [tomb, replacement]
    atomic(w.cloud, encode([tomb, replacement, entry("uc-duplicate", [], name=name)]))
    with pytest.raises(Error):
        writer.preview(w, adopt=True)


def test_automatic_rollback(ready, monkeypatch):
    before = ready.cloud.read_bytes()

    def fail(*args):
        raise Error("fault")

    monkeypatch.setattr(writer, "verify_written", fail)
    with pytest.raises(Error, match="自动回滚"):
        writer.apply(ready, writer.preview(ready))
    assert ready.cloud.read_bytes() == before


@pytest.mark.parametrize(
    "bad",
    [
        [entry("x"), entry("x")],
        [["x", {"key": "bad"}]],
        [[1]],
        [entry("x", [True])],
        [entry("x", [1, 1])],
        [entry("x", [-1])],
        [["user-collections.x", {"key": "user-collections.x", "value": "{}"}]],
    ],
)
def test_bad_schema(bad):
    with pytest.raises(Error):
        build.validate(bad)


def test_second_guard(ready, monkeypatch):
    calls = iter([False, True])
    monkeypatch.setattr(writer, "steam_running", lambda: next(calls))
    digest = writer.preview(ready)
    before = ready.cloud.read_bytes()
    with pytest.raises(Error):
        writer.apply(ready, digest)
    assert sha(ready.cloud.read_bytes()) == sha(before)
