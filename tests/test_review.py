from argparse import Namespace

import core
import incremental as inc
import pytest
import review_tools as rt
from conftest import entry, game
from core import LIB_COLS, PENDING, Error, atomic, cid, csv_bytes, encode, index, read, rows, sha


def opts(cmd, **kwargs):
    return Namespace(
        **{
            "cmd": cmd,
            "allow_partial": False,
            "size": 1,
            "dry_run": False,
            "prune": False,
            "a_from": None,
            "no_live_a": True,
            **kwargs,
        }
    )


def answer(folder, idx, **edits):
    manifest = read(folder / "manifest.json")
    run = folder / "runs" / sha(encode(manifest))
    name = f"batch_{idx:04}.json"
    chunk = read(run / "batches" / name)
    fixes = [
        {
            "appid": r["appid"],
            "B": [],
            "C": ["C10"],
            "D": ["D99"],
            "E": [],
            "certain": True,
            "evidence": "a, b | c",
            "source": "source",
            **edits,
        }
        for r in chunk["rows"]
    ]
    path = run / "results" / name
    atomic(path, encode({"batch_sha256": chunk["batch_sha256"], "rows": fixes}))
    return path


def test_partial_and_apply(w):
    rt.run(w, opts("prepare"))
    answer(w.three, 1)
    with pytest.raises(Error):
        rt.run(w, opts("merge"))
    rt.run(w, opts("merge", allow_partial=True))
    with pytest.raises(Error):
        rt.run(w, opts("apply"))
    snap = w.snapshot()
    rt.run(w, opts("apply", allow_partial=True, dry_run=True))
    assert snap == w.snapshot()
    rt.run(w, opts("apply", allow_partial=True))
    new = index(rows(w.table))
    assert new["10"]["B_series"] == "" and new["10"]["C_types"] == "C10"
    assert new["20"]["C_types"] == "C07"
    assert "20" in (w.three / "change_report.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "fault",
    [
        "dup",
        "unknown",
        "wrong_batch",
        "incomplete",
        "stale_digest",
        "stale_rules",
        "stale_table",
        "stray_file",
        "changed_report",
    ],
)
def test_bad_review(w, fault):
    rt.run(w, opts("prepare"))
    p = answer(w.three, 1)
    answer(w.three, 2)
    r = read(p)
    if fault == "dup":
        r["rows"] *= 2
    if fault == "unknown":
        r["rows"][0]["C"] = ["C87"]
    if fault == "wrong_batch":
        r["rows"][0]["appid"] = "20"
    if fault == "incomplete":
        r["rows"] = []
    if fault == "stale_digest":
        r["batch_sha256"] = "old"
    if fault == "stale_rules":
        atomic(w.rules, w.rules.read_bytes() + b" ")
    if fault == "stale_table":
        atomic(w.table, w.table.read_bytes() + b"\n")
    if fault == "stray_file":
        atomic(p.parent / "batch_023.csv", b"old")
    atomic(p, encode(r))
    cmd = "merge"
    if fault == "changed_report":
        rt.run(w, opts("merge"))
        atomic(w.three / "confirmed.csv", b"tampered")
        cmd = "apply"
    with pytest.raises(Error):
        rt.run(w, opts(cmd, allow_partial=True))


def test_incremental_pending_and_empty_delta(w):
    lib = rows(w.lib, LIB_COLS) + [game("30")]
    atomic(w.lib, csv_bytes(lib, LIB_COLS))
    inc.run(w, opts("detect", appids=["30", "30", "10"]))
    assert len(rows(w.five / "new_rows.csv", PENDING)) == 2
    inc.run(w, opts("prepare"))
    answer(w.five, 1, certain=False)
    answer(w.five, 2)
    inc.run(w, opts("merge"))
    inc.run(w, opts("apply"))
    assert set(index(rows(w.table))) == {"20", "30"}
    assert index(rows(w.table))["30"]["A_status"] == "A02"
    assert [r["appid"] for r in rows(w.pending, PENDING)] == ["10"]
    inc.run(w, opts("detect", appids=[]))
    inc.run(w, opts("prepare"))
    answer(w.five, 1)
    inc.run(w, opts("merge"))
    inc.run(w, opts("apply"))
    assert not rows(w.pending, PENDING)
    lib[0]["installed"] = "false"
    atomic(w.lib, csv_bytes(lib, LIB_COLS))
    inc.run(w, opts("detect", appids=[]))
    assert not rows(w.five / "new_rows.csv", PENDING)
    for cmd in ("prepare", "merge", "apply"):
        inc.run(w, opts(cmd))
    assert index(rows(w.table))["10"]["installed"] == "false"


def test_live_and_extras(w):
    c1, c2 = cid("A01", w.cfg), cid("A02", w.cfg)
    atomic(w.cloud, encode([entry(c1, [20, 101]), entry(c2, [10], removed=[10])]))
    inc.run(w, opts("sync-a", no_live_a=False))
    assert read(w.extras) == {"A01": ["101"]}
    by_id = index(rows(w.table))
    assert by_id["10"]["A_status"] == "" and by_id["20"]["A_status"] == "A01"
    atomic(w.cloud, encode([entry(c1, [10]), entry(c2, [10])]))
    with pytest.raises(Error):
        inc.run(w, opts("sync-a", no_live_a=False))


def test_incremental_ignores_stale_results(w):
    inc.run(w, opts("detect", appids=["10"]))
    atomic(w.lib, w.lib.read_bytes() + b"\n")
    with pytest.raises(Error):
        inc.run(w, opts("prepare"))


def test_rollback(w, monkeypatch):
    def fail(p, data):
        if p == w.pending:
            raise OSError("fault")
        atomic(p, data)

    snap = w.snapshot()
    monkeypatch.setattr(core, "atomic", fail)
    with pytest.raises(OSError):
        core.transaction(w.base, {w.table: b"new", w.pending: b"new"})
    assert w.snapshot() == snap and not (w.base / ".incomplete.json").exists()
