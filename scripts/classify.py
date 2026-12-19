"""Manage categories and full preclassification. All data lives outside the skill."""

import argparse
from pathlib import Path

from core import HERE, cli, encode, library, read, require, transaction
from metadata import fetch, predict
from rules import Rules, compare, extras, save_tables, tables


def run(w, args):
    if args.cmd == "init":
        require(not w.rules.exists(), "categories.json 已存在，不覆盖")
        obj = read(args.defs)
        if isinstance(obj, list):
            categories = [{"code": d["code"], "name": d["name"]} for d in obj]
            ids = [d["code"] for d in categories]

            def pick(code):
                return code if code in ids else ""

            first = next((c for c in ids if c.startswith("A")), "")
            obj = {
                "version": 2,
                "policy": {
                    "mode": "live",
                    "default": pick("A04") or first,
                    "new_installed": pick("A02") or first,
                    "tool": pick("E01"),
                    "tool_types": [c for c in ("C21", "C22") if c in ids],
                    "vendor_default": pick("D99"),
                },
                "categories": categories,
                "overrides": {},
                "genres": {},
            }
        rules = Rules(obj)
        transaction(w.base, {w.rules: encode(obj), w.two / "categories.md": rules.markdown()})
        print("类目已初始化:", w.rules)
        return
    snap = w.snapshot()
    games = library(w)
    if args.cmd == "fetch-info":
        fetch(w, games, args.refresh)
        return
    rules = Rules(read(w.rules))
    if args.cmd == "run":
        require(
            args.replace or not any(p.exists() for p in (w.table, w.pending, w.extras)),
            "总表已存在，优先用 incremental；确认重算才加 --replace",
        )
        items = predict(w, rules, games.values())
        save_tables(w, rules, items, extras(w, rules, items), snap, args.dry_run)
    elif args.cmd == "validate":
        items = tables(w, rules)
        compare(items, games, args.keep_removed)
        extras(w, rules, items)
        absent = [
            r["appid"]
            for r in items
            if not rules.tool(r) and r["installed"] == "true" and not r["A_status"]
        ]
        print(
            f"通过：{len(items)} 行 | 待确认 {sum(r['是否确定'] == '否' for r in items)} | {rules.mode} 模式已安装非工具无 A：",
            absent,
        )
    elif args.cmd == "docs":
        transaction(w.base, {w.two / "categories.md": rules.markdown()})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", allow_abbrev=False).add_argument(
        "--defs", type=Path, default=HERE / "categories.example.json"
    )
    sub.add_parser("fetch-info", allow_abbrev=False).add_argument("--refresh", action="store_true")
    r = sub.add_parser("run", allow_abbrev=False)
    r.add_argument("--replace", action="store_true")
    r.add_argument("--dry-run", action="store_true")
    sub.add_parser("validate", allow_abbrev=False).add_argument(
        "--keep-removed", action="store_true"
    )
    sub.add_parser("docs")
    cli(p, run)
