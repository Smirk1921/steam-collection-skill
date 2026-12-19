"""Validate current tables and build reproducible static collection entries."""

import argparse
import json
import time

from core import (
    FIELDS,
    cid,
    cli,
    decode,
    encode,
    library,
    number,
    read,
    require,
    sha,
    transaction,
)
from rules import Rules, codes, compare, extras, tables

PREFIX = "user-collections."


def collection(key, meta):
    require(type(meta.get("value")) is str, "收藏集 value 必须是 JSON 字符串")
    obj = decode(meta["value"])
    require(
        isinstance(obj, dict)
        and isinstance(obj.get("id"), str)
        and obj["id"]
        and key == PREFIX + obj["id"]
        and isinstance(obj.get("name"), str)
        and obj["name"].strip(),
        "收藏集 id、名称或 key 错误",
    )
    for f in ("added", "removed"):
        ids = obj.get(f, [])
        require(
            isinstance(ids, list)
            and all(type(a) is int and number(a) for a in ids)
            and len(set(ids)) == len(ids),
            "收藏集 appid 数组无效",
        )
    require(isinstance(obj.get("added"), list) or "filterSpec" in obj, "不支持的收藏集结构")
    return obj


def validate(entries):
    require(isinstance(entries, list), "Steam 文件应为数组")
    seen = set()
    for item in entries:
        require(isinstance(item, list) and len(item) == 2, "无效 Steam 二元组")
        k, m = item
        require(
            isinstance(k, str)
            and k
            and k not in seen
            and isinstance(m, dict)
            and k == m.get("key"),
            "无效或重复 Steam key",
        )
        seen.add(k)
        if k.startswith(PREFIX) and not m.get("is_deleted"):
            collection(k, m)
    return entries


def managed(w, rules):
    result = {PREFIX + cid(c, w.cfg): c for c in rules.defs}
    require(len(result) == len(rules.defs), "收藏集 ID 冲突")
    return result


def replacements(owned, rules, entries):
    """Recognize only a unique static successor to a tombstoned deterministic ID."""
    by_name = {}
    for k, m in entries:
        if k not in owned and k.startswith(PREFIX + "uc-") and not m.get("is_deleted"):
            obj = collection(k, m)
            by_name.setdefault(obj["name"], []).append((k, obj))
    aliases = {}
    for k, m in entries:
        if k not in owned or not m.get("is_deleted"):
            continue
        code = owned[k]
        candidates = by_name.get(rules.defs[code]["name"], [])
        if not candidates:
            continue
        require(
            len(candidates) == 1 and "filterSpec" not in candidates[0][1],
            f"{code}: 同名替代项不唯一或为动态收藏集",
        )
        aliases[k] = candidates[0][0]
    return aliases


def live_a(w, rules, path):
    return members_a(w, rules, validate(read(path)))


def members_a(w, rules, entries, *, required=True):
    owned = managed(w, rules)
    for old, new in replacements(owned, rules, entries).items():
        owned[new] = owned.pop(old)
    live = {}
    found = False
    for k, m in entries:
        code = owned.get(k, "")
        if code.startswith("A"):
            found = True
            if m.get("is_deleted"):
                continue
            obj = collection(k, m)
            require("filterSpec" not in obj, "A 类不是静态收藏集")
            for a in sorted(set(obj["added"]) - set(obj.get("removed", []))):
                require(str(a) not in live, f"live A 多重归属: {a}")
                live[str(a)] = code
    require(found or not required, "未找到当前命名空间的 A 类，请检查账号、旧盐或选择不校准")
    return live


def build(w, ts, keep_removed):
    snap = w.snapshot()
    rules = Rules(read(w.rules))
    items = tables(w, rules)
    games = library(w)
    compare(items, games, keep_removed)
    require(all(r["是否确定"] == "是" for r in items), "还有待确认项，拒绝生成写入文件")
    extra = extras(w, rules, items)
    members = {c: [] for c in rules.defs}
    for row in items:
        for g in FIELDS:
            for code in codes(row, g):
                members[code].append(int(row["appid"]))
    for c, ids in extra.items():
        members[c].extend(map(int, ids))
    entries = []
    definitions = []
    for code, d in rules.defs.items():
        ident = cid(code, w.cfg)
        key = PREFIX + ident
        ids = sorted(members[code])
        definitions.append(
            {
                "code": code,
                "name": d["name"],
                "count": len(ids),
                "id": ident,
                "group": code[0],
                "exclusive": code.startswith("A"),
                "installedOnly": code.startswith("A") and rules.mode == "strict",
            }
        )
        if not ids:
            continue
        obj = {"id": ident, "name": d["name"], "added": ids, "removed": []}
        entries.append(
            [
                key,
                {
                    "key": key,
                    "timestamp": ts,
                    "value": json.dumps(obj, ensure_ascii=False, separators=(",", ":")),
                    "version": "2658",
                    "conflictResolutionMethod": "custom",
                    "strMethodId": "union-collections",
                },
            ]
        )
    validate(entries)
    require(entries and w.snapshot() == snap, "空构建或输入文件变化")
    result = {
        w.four / "steam_collections.json": encode(entries),
        w.four / "collection_definitions.json": encode(definitions),
    }
    result[w.four / "build.json"] = encode(
        {
            "inputs": snap,
            "timestamp": ts,
            "keep_removed": keep_removed,
            "retained": sorted({r["appid"] for r in items} - games.keys()),
            "files": {p.name: sha(buf) for p, buf in result.items()},
        }
    )
    return result, entries, rules


def verified(w):
    record = read(w.four / "build.json")
    require(
        type(record["timestamp"]) is int
        and 0 < record["timestamp"] <= time.time() + 60
        and type(record["keep_removed"]) is bool,
        "构建记录非法",
    )
    files, entries, rules = build(w, record["timestamp"], record["keep_removed"])
    require(
        all(path.read_bytes() == data for path, data in files.items()),
        "构建已过期或被修改，请重新 build",
    )
    return entries, rules, record


def run(w, args):
    files, entries, _ = build(w, int(time.time()), args.keep_removed)
    transaction(w.base, files)
    print(f"已生成 {len(entries)} 个非空收藏集。下一步 write_steam.py plan")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--keep-removed", action="store_true")
    cli(p, run)
