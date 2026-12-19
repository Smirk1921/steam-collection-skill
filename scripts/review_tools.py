"""Content-addressed review batches shared by full and incremental classification."""

import argparse

from core import (
    COLS,
    FIELDS,
    PENDING,
    atomic,
    cli,
    csv_bytes,
    encode,
    index,
    library,
    read,
    require,
    sha,
    transaction,
)
from rules import Rules, compare, extras, save_tables, split, tables


def batches(items, snapshot, size):
    require(1 <= size <= 200, "批次大小必须在 1–200 之间")
    index(items)
    ordered = sorted(items, key=lambda r: (r["是否确定"] == "是", int(r["appid"])))
    chunks = {}
    manifest = {"schema": 2, "source": snapshot, "size": size, "batches": {}}
    for i in range(0, len(ordered), size):
        name = f"batch_{i // size + 1:04}"
        chunk = ordered[i : i + size]
        data = {"batch": name, "source_sha256": sha(encode(snapshot)), "rows": chunk}
        digest = sha(encode(data))
        manifest["batches"][name] = {"appids": [x["appid"] for x in chunk], "sha256": digest}
        chunks[name] = encode({**data, "batch_sha256": digest})
    return manifest, chunks


def prepare(folder, items, snapshot, size):
    manifest, chunks = batches(items, snapshot, size)
    run = folder / "runs" / sha(encode(manifest))
    (run / "results").mkdir(parents=True, exist_ok=True)
    for name, data in chunks.items():
        atomic(run / "batches" / (name + ".json"), data)
    atomic(folder / "manifest.json", encode(manifest))
    print(f"待处理 {len(items)} | 批次 {len(chunks)} | 本轮目录 {run}")
    return run


def reviewed(row, fix, rules):
    keys = {"appid", "B", "C", "D", "E", "certain", "evidence", "source"}
    require(isinstance(fix, dict) and set(fix) == keys, "结果字段不匹配")
    require(
        type(fix["certain"]) is bool
        and all(isinstance(fix[k], str) and fix[k].strip() for k in ("evidence", "source")),
        "结果需布尔确定性、依据和来源",
    )
    out = dict(row)
    for group in "BCDE":
        values = fix[group]
        require(
            isinstance(values, list) and all(isinstance(c, str) for c in values),
            "代码必须为字符串数组",
        )
        rules.check_codes(values, group)
        out[FIELDS[group]] = ";".join(values)
    out.update(
        {
            "是否确定": "是" if fix["certain"] else "否",
            "判断依据": fix["evidence"],
            "查询来源": fix["source"],
        }
    )
    out.pop("待确认原因", None)
    if not fix["certain"]:
        out["待确认原因"] = fix["evidence"]
    rules.status(out)
    rules.validate(out)
    return out


def merged(folder, items, snapshot, rules, partial):
    current = read(folder / "manifest.json")
    manifest, chunks = batches(items, snapshot, current["size"])
    require(manifest == current, "复核输入、账号或规则已变，重新 prepare")
    run = folder / "runs" / sha(encode(manifest))
    paths = {p.name: p for p in (run / "results").iterdir()}
    require(paths.keys() <= {name + ".json" for name in chunks}, "存在非本轮结果文件")
    source = index(items)
    fixes = {}
    missing = []
    report = []
    for name, meta in manifest["batches"].items():
        require((run / "batches" / (name + ".json")).read_bytes() == chunks[name], "批次内容已变化")
        path = paths.get(name + ".json")
        if not path:
            missing.extend(meta["appids"])
            continue
        data = read(path)
        require(
            set(data) == {"batch_sha256", "rows"}
            and data["batch_sha256"] == meta["sha256"]
            and isinstance(data["rows"], list),
            f"{name}: 结果未绑定批次或格式错误",
        )
        ids = set(meta["appids"])
        for fix in data["rows"]:
            a = fix["appid"]
            require(a in ids and a not in fixes, f"{name}: 错批或重复 appid")
            fixes[a] = reviewed(source[a], fix, rules)
            changed = [
                f"{k}: {source[a][k]} → {fixes[a][k]}"
                for k in [*FIELDS.values(), "是否确定"]
                if source[a][k] != fixes[a][k]
            ]
            if changed:
                report.append(f"{a} " + ", ".join(changed))
        require(ids <= fixes.keys(), f"{name}: 批内结果不完整")
    require(
        not missing or partial,
        f"缺少 {len(missing)} 款的复核结果；确认允许整批缺失才加 --allow-partial",
    )
    out = [fixes.get(a, r) for a, r in source.items()]
    pre, pend = split(out)
    stats = f"已复核 {len(fixes)}/{len(items)} | 变化 {len(report)} | 待确认 {len(pend)}"
    print(stats)
    report = [stats, "未复核 appid（保留输入）: " + " ".join(missing), *report]
    files = {
        folder / "confirmed.csv": csv_bytes(pre, COLS),
        folder / "pending.csv": csv_bytes(pend, PENDING),
        folder / "change_report.txt": ("\n".join(report) + "\n").encode(),
    }
    files[folder / "merge.json"] = encode(
        {
            "manifest": sha(encode(manifest)),
            "missing": missing,
            "output": {p.name: sha(buf) for p, buf in files.items()},
        }
    )
    return out, files


def process(w, args, folder, items, snapshot, rules):
    if args.cmd == "prepare":
        prepare(folder, items, snapshot, args.size)
        return
    out, files = merged(folder, items, snapshot, rules, args.allow_partial)
    if args.cmd == "merge":
        transaction(w.base, files)
        return
    require(
        all(path.read_bytes() == data for path, data in files.items()),
        "结果或汇总已变，请重新 merge 并审核",
    )
    return out


def add_commands(sub):
    sub.add_parser("prepare", allow_abbrev=False).add_argument("--size", type=int, default=25)
    sub.add_parser("merge", allow_abbrev=False).add_argument("--allow-partial", action="store_true")
    apply = sub.add_parser("apply", allow_abbrev=False)
    apply.add_argument("--allow-partial", action="store_true")
    apply.add_argument("--dry-run", action="store_true")
    return apply


def run(w, args):
    snap = w.snapshot()
    rules = Rules(read(w.rules))
    items = tables(w, rules)
    compare(items, library(w))
    result = process(w, args, w.three, items, snap, rules)
    if result is not None:
        save_tables(w, rules, result, extras(w, rules, items), snap, args.dry_run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    add_commands(parser.add_subparsers(dest="cmd", required=True))
    cli(parser, run)
