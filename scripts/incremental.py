"""Detect changes, retry pending, review only targets, and reconcile manual A states."""

import argparse
from pathlib import Path

from build_collections import live_a
from core import (
    PENDING,
    cli,
    csv_bytes,
    encode,
    index,
    library,
    number,
    read,
    require,
    rows,
    sha,
    target,
    transaction,
)
from metadata import fetch, predict
from review_tools import add_commands, process
from rules import Rules, extras, save_tables, tables


def delta(lib, old, forced):
    require(set(forced) <= lib.keys(), "指定的 appid 不在本次库存")
    return [a for a in lib if a not in old or old[a]["是否确定"] == "否" or a in forced]


def stage(w, items, snap, forced):
    raw = csv_bytes(items, PENDING)
    record = {
        "source": snap,
        "forced": forced,
        "targets": list(index(items)),
        "rows_sha256": sha(raw),
    }
    return {w.five / "new_rows.csv": raw, w.five / "detect.json": encode(record)}


def detect(w, args, lib, old, rules, snap):
    forced = sorted(set(map(number, args.appids)))
    ids = delta(lib, old, forced)
    pending = []
    for a in ids:
        row = dict(old.get(a, {}))
        row.update({k: lib[a][k] for k in ("appid", "name", "installed")})
        for f in PENDING:
            row.setdefault(f, "")
        row["是否确定"] = "否"
        row["待确认原因"] = row["待确认原因"] or "待复核或分类"
        rules.status(row, a not in old)
        pending.append(row)
    changes = stage(w, pending, snap, forced)
    lines = []
    for mark, subset in (
        ("新增", lib.keys() - old.keys()),
        ("移除", old.keys() - lib.keys()),
        ("指定", forced),
        ("待确认", [a for a in old if old[a]["是否确定"] == "否"]),
        (
            "安装/名称变化",
            [
                a
                for a in lib.keys() & old.keys()
                if any(lib[a][k] != old[a][k] for k in ("installed", "name"))
            ],
        ),
    ):
        lines.append(f"{mark} {len(subset)}: " + " ".join(sorted(subset, key=int)))
    changes[w.five / "diff_report.txt"] = ("\n".join(lines) + "\n").encode()
    transaction(w.base, changes)
    print("\n".join(lines), f"\n待处理 {len(ids)}")


def reconcile(w, rules, items, old, opts):
    no_live = getattr(opts, "no_live_a", False)
    if rules.mode == "strict" or not rules.policy["default"]:
        require(not opts.a_from and opts.cmd != "sync-a", "sync-a 仅用于启用 A 的 live 模式")
        live = None
        extra = {}
    elif no_live:
        live = None
        extra = extras(w, rules, list(old.values()))
        by_app = {str(a): c for c, ids in extra.items() for a in ids}
        for r in items:
            if r["appid"] in by_app:
                r["A_status"] = by_app.pop(r["appid"])
        extra = {}
        for a, c in by_app.items():
            extra.setdefault(c, []).append(a)
    else:
        live = live_a(w, rules, opts.a_from or target(w.cfg))
        extra = {}
        inside = index(items)
        for a, c in live.items():
            if a not in inside:
                extra.setdefault(c, []).append(a)
        for ids in extra.values():
            ids.sort(key=int)
    for row in items:
        a = row["appid"]
        if live is not None:
            if a in live:
                row["A_status"] = live[a]
            elif a in old:
                row["A_status"] = ""
        if getattr(opts, "clear_a_on_uninstall", False) and row["installed"] == "false":
            row["A_status"] = ""
        rules.status(row)
    print(
        "A 变化:",
        sum(r["A_status"] != old.get(r["appid"], {}).get("A_status", "") for r in items),
        "表外 A:",
        sum(map(len, extra.values())),
    )
    return extra, live


def run(w, args):
    snap = w.snapshot()
    rules = Rules(read(w.rules))
    lib = library(w)
    old = index(tables(w, rules))
    if args.cmd == "detect":
        detect(w, args, lib, old, rules, snap)
        return
    if args.cmd == "sync-a":
        out = [dict(r) for r in old.values()]
        extra, live = reconcile(w, rules, out, old, args)
        save_tables(w, rules, out, extra, snap, args.dry_run, allow_removed=True, live=live)
        return
    items = rows(w.five / "new_rows.csv", PENDING)
    record = read(w.five / "detect.json")
    forced = record["forced"]
    require(
        record["source"] == snap
        and record["targets"] == delta(lib, old, forced) == list(index(items))
        and record["rows_sha256"] == sha((w.five / "new_rows.csv").read_bytes()),
        "增量输入过期或已改动，重新 detect",
    )
    if args.cmd in ("fetch-info", "classify"):
        if args.cmd == "fetch-info" and items:
            fetch(w, index(items), args.refresh)
        predictions = predict(w, rules, items, lib.keys() - old.keys())
        for r in predictions:
            if r["appid"] in old:
                r["A_status"] = old[r["appid"]]["A_status"]
                rules.status(r)
        transaction(w.base, stage(w, predictions, snap, forced))
        return
    fixes = process(w, args, w.five, items, record, rules)
    if fixes is None:
        return
    out = {a: dict(r) for a, r in old.items() if a in lib or not args.prune}
    out.update(index(fixes))
    for a, r in lib.items():
        out[a].update({"installed": r["installed"], "name": r["name"]})
    merged = list(out.values())
    extra, live = reconcile(w, rules, merged, old, args)
    save_tables(
        w, rules, merged, extra, snap, args.dry_run, allow_removed=not args.prune, live=live
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("detect", allow_abbrev=False).add_argument("appids", nargs="*")
    sub.add_parser("fetch-info", allow_abbrev=False).add_argument("--refresh", action="store_true")
    sub.add_parser("classify")
    sync = sub.add_parser("sync-a", allow_abbrev=False)
    sync.add_argument("--from", dest="a_from", type=Path)
    sync.add_argument("--dry-run", action="store_true")
    apply = add_commands(sub)
    apply.add_argument("--prune", action="store_true")
    apply.add_argument("--clear-a-on-uninstall", action="store_true")
    group = apply.add_mutually_exclusive_group()
    group.add_argument("--no-live-a", action="store_true")
    group.add_argument("--a-from", type=Path)
    cli(p, run)
