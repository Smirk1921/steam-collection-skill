"""Offline plan / pinned apply / restore. Only explicitly managed static IDs may change."""

import argparse
import hmac
import json
import os
import re
import subprocess
import sys
import uuid

from build_collections import (
    PREFIX,
    collection,
    managed,
    members_a,
    replacements,
    validate,
    verified,
)
from core import Error, atomic, cli, decode, encode, lock, read, require, sha, target

PROCESSES = {"steam.exe", "steamwebhelper.exe", "steamservice.exe"}


def steam_running():
    if sys.platform != "win32":
        return None
    import winreg

    system = os.path.join(os.environ["SystemRoot"], "System32")
    checks = []
    try:
        proc = subprocess.run(
            [
                os.path.join(system, "WindowsPowerShell", "v1.0", "powershell.exe"),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "$ErrorActionPreference='Stop'; @(Get-Process | Where-Object { $_.ProcessName -in 'steam','steamwebhelper','steamservice' }).Count",
            ],
            check=False,
            timeout=20,
            capture_output=True,
        )
        if proc.returncode == 0 and proc.stdout.strip().isdigit():
            checks.append(int(proc.stdout) > 0)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc = subprocess.run(
            [os.path.join(system, "tasklist.exe"), "/FO", "CSV", "/NH"],
            check=False,
            timeout=20,
            capture_output=True,
        )
        names = set(re.findall(rb'^"([^"]+)","[0-9]+"', proc.stdout.lower(), re.M))
        if proc.returncode == 0 and names:
            checks.append(any(name.encode() in names for name in PROCESSES))
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as key:
            if int(winreg.QueryValueEx(key, "ActiveUser")[0]):
                return True
    except (OSError, ValueError, TypeError):
        pass
    if any(checks):
        return True
    return False if len(checks) == 2 else None


def guard():
    require(
        steam_running() is False,
        "Steam 正在运行或无法确认已退出。真实写入仅支持 Windows；完全退出后重试",
    )


def diff(old, new):
    def collections(entries):
        return {
            k: collection(k, m)
            for k, m in entries
            if k.startswith(PREFIX) and not m.get("is_deleted")
        }

    a, b = collections(old), collections(new)
    changes = []
    for k in sorted(a.keys() | b.keys()):
        if a.get(k) == b.get(k):
            continue
        left, right = a.get(k, {}), b.get(k, {})
        before = set(left.get("added", [])) - set(left.get("removed", []))
        after = set(right.get("added", [])) - set(right.get("removed", []))
        changes.append(
            {
                "key": k,
                "before": left.get("name"),
                "after": right.get("name"),
                "add": sorted(after - before),
                "remove": sorted(before - after),
            }
        )
    return changes


def patch(w, orig, replace_a, adopt=False):
    new, rules, record = verified(w)
    wanted = dict(new)
    owned = managed(w, rules)
    aliases = replacements(owned, rules, orig)
    if aliases:
        require(
            adopt,
            "存在同名替代收藏集（"
            + ", ".join(owned[k] for k in aliases)
            + "），核实后可用 plan --adopt-replacements",
        )
    for old, k in aliases.items():
        owned[k] = owned.pop(old)
        require(old in wanted, "同名替代项将被清空，拒绝接管")
        m = wanted.pop(old)
        obj = collection(old, m)
        obj["id"] = k[len(PREFIX) :]
        wanted[k] = {
            **m,
            "key": k,
            "value": json.dumps(obj, ensure_ascii=False, separators=(",", ":")),
        }
    result = []
    for k, m in orig:
        if k not in owned:
            result.append([k, m])
            continue
        change = wanted.pop(k, None)
        if m.get("is_deleted"):
            require(change is None, "命中已删除的托管 ID，拒绝自动复活")
            result.append([k, m])
            continue
        current = collection(k, m)
        require("filterSpec" not in current, "托管 ID 与动态收藏集冲突")
        if change is not None and current == collection(k, change):
            result.append([k, m])
            continue
        if change is not None:
            result.append([k, change])
    result.extend([k, m] for k, m in wanted.items())
    validate(result)
    if rules.mode == "live" and not replace_a:
        baseline = read(w.live) if w.live.exists() else None
        current_a = members_a(w, rules, orig, required=False)
        found = any(owned.get(k, "").startswith("A") for k, _ in orig)
        for delta in diff(orig, result):
            if not owned.get(delta["key"], "").startswith("A"):
                continue
            if delta["remove"] or (
                delta["add"] and (found or baseline is not None) and baseline != current_a
            ):
                raise Error("live A 发生变化，先核对同步或确认后用 plan --replace-a")
    return result, record, aliases


def backups(w, path, uid):
    require(isinstance(uid, str) and re.fullmatch("[a-f0-9]{32}", uid), "无效备份 ID")
    return w.four / "backup" / uid, path.with_name(path.stem + "-backup-" + uid + ".json")


def proposal(w, restore=None, replace_a=False, adopt=False):
    aliases = {}
    path = target(w.cfg)
    raw = path.read_bytes()
    old = validate(decode(raw))
    if restore:
        folder, _ = backups(w, path, restore)
        receipt = read(folder / "receipt.json")
        require(
            receipt["account"] == w.account and receipt["target"] == str(path),
            "备份与账号或路径不符",
        )
        blob = (folder / "original.json").read_bytes()
        require(sha(blob) == receipt["before"], "备份摘要不一致")
        updated = validate(decode(blob))
        build = None
    else:
        updated, build, aliases = patch(w, old, replace_a, adopt)
        blob = (
            raw
            if old == updated
            else json.dumps(
                updated, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode()
        )
    changes = diff(old, updated)
    plan = {
        "schema": 2,
        "account": w.account,
        "target": str(path),
        "before": sha(raw),
        "after": sha(blob),
        "restore": restore,
        "replace_a": replace_a,
        "adopt": adopt,
        "replacements": aliases,
        "build": build,
        "changes": changes,
    }
    return plan, path, raw, blob


def preview(w, restore=None, replace_a=False, dry=False, adopt=False):
    plan, path, _, _ = proposal(w, restore, replace_a, adopt)
    data = encode(plan)
    digest = sha(data)
    print("目标:", path)
    if plan["replacements"]:
        print("接管同名静态替代项:", plan["replacements"])
    if restore:
        print("恢复整个文件，包括非收藏集数据。备份 ID:", restore)
    if plan["build"]:
        print("保留已移除游戏数:", len(plan["build"]["retained"]))
    for item in plan["changes"]:
        print(
            f"{item['before'] or '∅'} → {item['after'] or '∅'}  +{len(item['add'])} -{len(item['remove'])}"
        )
    print(f"变更 {len(plan['changes'])} 个收藏集 | 备份位置：{w.four / 'backup'} 和 {path.parent}")
    if not dry:
        file = w.four / "plans" / (digest + ".json")
        atomic(file, data)
        print("计划:", file, "\nSHA256:", digest)
    return digest


def apply(w, digest):
    require(re.fullmatch("[0-9a-f]{64}", digest), "必须提供已审阅的完整 SHA-256")
    data = (w.four / "plans" / (digest + ".json")).read_bytes()
    require(hmac.compare_digest(sha(data), digest), "计划被修改")
    approved = decode(data)
    path = target(w.cfg)
    guard()
    with lock(path.with_name(".steam-collection.lock")):
        plan, actual, raw, blob = proposal(
            w, approved["restore"], approved["replace_a"], approved["adopt"]
        )
        require(
            path == actual and encode(plan) == data,
            "目标、规则或分类已变化，需要重新生成并确认计划",
        )
        if blob == raw:
            print("没有变化，不写入。")
            return
        uid = uuid.uuid4().hex
        folder, side = backups(w, path, uid)
        folder.mkdir(parents=True, exist_ok=False)
        require(not side.exists(), "备份名称冲突")
        atomic(folder / "original.json", raw)
        atomic(side, raw)
        require(side.read_bytes() == raw == (folder / "original.json").read_bytes(), "备份回读失败")
        atomic(folder / "plan.json", data)
        if not plan["restore"]:
            for key, p in w.sources.items():
                if p.exists():
                    buf = p.read_bytes()
                    require(sha(buf) == plan["build"]["inputs"][key], "源文件已变化")
                    atomic(folder / p.name, buf)
            atomic(
                folder / "steam_collections.json", (w.four / "steam_collections.json").read_bytes()
            )
        receipt = {
            "account": w.account,
            "target": str(path),
            "before": sha(raw),
            "after": sha(blob),
            "plan": digest,
            "id": uid,
            "backup": str(side),
        }
        atomic(folder / "receipt.json", encode(receipt))
        print("备份 ID:", uid, "\n备份:", folder, side, flush=True)
        guard()
        if plan["build"]:
            require(
                w.snapshot() == plan["build"]["inputs"] and verified(w)[2] == plan["build"],
                "构建已过期",
            )
        require(target(w.cfg) == path and path.read_bytes() == raw, "目标文件已变化，取消写入")
        atomic(path, blob)
        try:
            verify_written(path, blob)
        except BaseException:
            if path.read_bytes() == blob:
                atomic(path, raw)
                require(path.read_bytes() == raw, "自动回滚失败，请检查备份")
                raise Error("校验失败，已自动回滚") from None
            raise Error("目标内容被其他进程改变，未强制覆盖；请核对备份") from None
        print("写入及回读成功。恢复计划：write_steam.py restore", uid)
        atomic(w.four / "last_write.json", encode(receipt))


def verify_written(path, expected):
    actual = path.read_bytes()
    require(actual == expected, "回读内容不符")
    validate(decode(actual))


def run(w, args):
    if args.cmd == "apply":
        apply(w, args.confirm)
    elif args.cmd == "restore":
        preview(w, restore=args.backup, dry=args.dry_run)
    else:
        preview(w, replace_a=args.replace_a, dry=args.dry_run, adopt=args.adopt_replacements)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", action="store_true", help="只预览，不保存计划")
    p.set_defaults(replace_a=False, adopt_replacements=False)
    sub = p.add_subparsers(dest="cmd")
    plan = sub.add_parser("plan", allow_abbrev=False)
    plan.add_argument("--replace-a", action="store_true")
    plan.add_argument("--adopt-replacements", action="store_true")
    restore = sub.add_parser("restore", allow_abbrev=False)
    restore.add_argument("backup")
    sub.add_parser("apply", allow_abbrev=False).add_argument("--confirm", required=True)

    def dispatch(w, args):
        require(not args.dry_run or args.cmd != "apply", "--dry-run 不可与 apply 同用")
        require(
            args.cmd or args.dry_run, "选择 plan、restore 或 apply --confirm；仅预览用 --dry-run"
        )
        run(w, args)

    cli(p, dispatch)
