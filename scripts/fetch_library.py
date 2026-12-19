"""Read ownership and installation independently. No session export or persistent profile."""

import argparse
import html
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from core import (
    LIB_COLS,
    Error,
    cli,
    csv_bytes,
    index,
    library,
    number,
    require,
    rows,
    steam_root,
    transaction,
)
from metadata import get

NON_GAME_PAT = re.compile(
    r"(friend['’]?s?\s*pass|好友通行证|(?:^|[\s\-–—:：])demo(?:\s+version)?\s*$|试玩版?$)", re.I
)


def scan_installed(root):
    apps = root / "steamapps"
    libs = {apps}
    vdf = apps / "libraryfolders.vdf"
    if vdf.exists():
        for raw in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8-sig")):
            folder = Path(raw.replace("\\\\", "\\"))
            require(folder.is_absolute(), "无效的 Steam 库路径")
            libs.add(folder / "steamapps")
    out = set()
    for lib in libs:
        require(lib.is_dir(), "有 Steam 库目录不可读，停止更新安装状态")
        for path in lib.iterdir():
            if not re.fullmatch(r"appmanifest_[0-9]+\.acf", path.name):
                continue
            match = re.search(r'"appid"\s+"(\d+)"', path.read_text(encoding="utf-8-sig"))
            require(match and match[1] == path.stem.split("_")[1], "manifest 损坏或 ID 不匹配")
            out.add(number(match[1]))
    return out


def ownership(items):
    out = {}
    for item in items:
        if item.get("family_shared") or not item.get("appid"):
            continue
        a = number(item["appid"])
        require(a not in out and (item.get("name") or "").strip(), "所有权列表包含重复或无名称条目")
        out[a] = item["name"].strip()
    return out


def parse_games(page):
    """Only accept structured ownership blocks; unrelated store links are not inventory."""
    u = html.unescape(page)
    for _ in range(4):
        marker = re.search(r'"queryKey"\s*:\s*\[\s*"OwnedGames"', u)
        require(
            len(re.findall(r'"queryKey"\s*:\s*\[\s*"OwnedGames"', u)) <= 1,
            "存在多组所有权数据，拒绝混合账号",
        )
        if marker:
            candidates = list(re.finditer(r'"data"\s*:\s*(?=\[)', u[: marker.start()]))
            if candidates:
                try:
                    items, _ = json.JSONDecoder().raw_decode(u, candidates[-1].end())
                except json.JSONDecodeError:
                    pass
                else:
                    return ownership(items)
        m = re.search(r"\brgGames\s*=\s*(?=\[)", u)
        if m:
            try:
                items, _ = json.JSONDecoder().raw_decode(u, m.end())
                return ownership(items)
            except json.JSONDecodeError:
                pass
        u = u.replace(r"\"", '"').replace(r"\\", "\\")
    return {}


def profile(url, page, account):
    final = urlsplit(url)
    require(
        final.scheme == "https" and final.hostname == "steamcommunity.com", "不是 Steam 社区页面"
    )
    ids = set(
        re.findall(
            r'(?:g_rgProfileData\s*=\s*\{[^{}]*?"steamid"\s*:\s*|["\x27]OwnedGames["\x27]\s*,\s*)["\x27]?(\d{17})\b',
            html.unescape(page).replace(r"\"", '"'),
        )
    )
    canonical = final.path.rstrip("/") == f"/profiles/{account}/games"
    alias = re.fullmatch(r"/id/[^/]+/games/?", final.path)
    require(
        (canonical or (alias and ids == {account})) and not ids - {account},
        "未能确认目标账号，或页面跳转到其他账号",
    )
    return parse_games(page)


def public(cfg, url):
    key = os.getenv("STEAM_API_KEY")
    if key:
        r = get(
            "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/",
            cfg["proxy"],
            params={
                "key": key,
                "steamid": cfg["steamid64"],
                "include_appinfo": 1,
                "include_played_free_games": 1,
            },
            allow_redirects=False,
        )
        if r is not None and r.status_code == 200:
            try:
                data = r.json().get("response", {})
            except ValueError:
                data = {}
            if isinstance(data, dict) and data.get("games"):
                require(
                    len(data["games"]) == data.get("game_count", len(data["games"])),
                    "API 游戏数量不完整",
                )
                return ownership(data["games"]), "Web API"
    r = get(url, cfg["proxy"])
    require(r is not None and r.status_code == 200, "社区页请求失败，请检查网络或用 --login")
    return profile(r.url, r.text, cfg["steamid64"]), "公开社区页"


def browser(cfg, url, licenses):
    try:
        from playwright.sync_api import Error as BrowserError
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise Error("请安装 requirements-browser.txt") from None
    try:
        with sync_playwright() as p:
            for channel in ("msedge", "chrome", None):
                try:
                    b = p.chromium.launch(
                        channel=channel,
                        headless=False,
                        proxy={"server": cfg["proxy"]} if cfg["proxy"] else None,
                    )
                    break
                except BrowserError:
                    continue
            else:
                raise Error("请安装 Edge、Chrome 或 Playwright Chromium")
            try:
                ctx = b.new_context(accept_downloads=False)
                page = ctx.new_page()
                page.goto("https://steamcommunity.com/login/home/", wait_until="domcontentloaded")
                print("请在 Steam 官方窗口手动登录；不导出或保存登录凭据。", flush=True)
                page.wait_for_url(
                    re.compile(r"^https://steamcommunity\.com/(?:id/|profiles/|my/|home/|$)"),
                    timeout=540000,
                )
                page.goto(url, wait_until="domcontentloaded")
                games = profile(page.url, page.content(), cfg["steamid64"])
                audit = []
                if licenses:
                    page.goto(
                        "https://store.steampowered.com/account/licenses/",
                        wait_until="domcontentloaded",
                    )
                    names = page.locator(
                        ".license_game_name, .license_row .license_name"
                    ).all_text_contents()
                    known = {x.casefold() for x in games.values()}
                    audit = [f"许可页可见 {len(names)} 行（仅当前页按名称比对，不作所有权依据）"]
                    audit.extend(
                        "? " + n.strip() for n in names if n.strip().casefold() not in known
                    )
                return games, audit
            finally:
                b.close()
    except BrowserError:
        raise Error("浏览器登录或页面加载失败，请检查登录账号、网络和浏览器") from None


def run(w, args):
    cfg = dict(w.cfg)
    if args.no_proxy:
        cfg["proxy"] = ""
    require(not args.licenses or args.login, "--licenses 需要 --login")
    require(not args.offline or not args.skip_installed, "离线更新需要本机 Steam 库")
    old = library(w) if w.lib.exists() else {}
    audit = []
    if args.import_csv:
        items = rows(args.import_csv, LIB_COLS)
        src = "用户导入"
    else:
        inst = scan_installed(steam_root(cfg)) if not args.skip_installed else None
        url = f"https://steamcommunity.com/profiles/{cfg['steamid64']}/games/?tab=all"
        if args.offline:
            own = {a: r["name"] for a, r in old.items()}
            src = "离线：只刷新已知库存安装状态，无法发现新购买/退款"
        elif args.login:
            own, audit = browser(cfg, url, args.licenses)
            src = "临时浏览器"
        else:
            own, src = public(cfg, url)
        require(own, "未取得所有权数据，不覆盖旧表；检查账号或使用 --login")
        excluded = set(cfg["non_game_appids"]) | {"228980"}
        items = []
        for a in sorted(own, key=int):
            if not args.offline and (a in excluded or NON_GAME_PAT.search(own[a])):
                continue
            installed = (
                old.get(a, {}).get("installed", "false") if inst is None else str(a in inst).lower()
            )
            items.append(
                {
                    "appid": a,
                    "name": own[a],
                    "installed": installed,
                    "store_url": f"https://store.steampowered.com/app/{a}",
                }
            )
        if inst is None:
            audit.append("未扫描安装状态：沿用旧值，新款暂设 false")
        else:
            audit.append(
                "仅本地 manifest（未计入所有权）: " + " ".join(sorted(inst - set(own) - excluded))
            )
    cur = index(items)
    require(cur, "空库存，拒绝覆盖")
    added = cur.keys() - old.keys()
    removed = old.keys() - cur.keys()
    changed = [a for a in cur.keys() & old.keys() if old[a]["installed"] != cur[a]["installed"]]
    summary = f"{src} | 库存 {len(cur)} | 已装 {sum(r['installed'] == 'true' for r in items)} | 新增 {len(added)} | 移除 {len(removed)} | 安装变化 {len(changed)}"
    print(summary)
    report = [summary, *audit]
    for mark, ids in (("+", added), ("-", removed), ("*", changed)):
        report.extend(f"{mark} {a} {(cur.get(a) or old[a])['name']}" for a in sorted(ids, key=int))
    if args.dry_run:
        print("\n".join(report[1:]))
        return
    require(
        not removed or args.accept_removals,
        "发现移除，请先 --dry-run 检查，确认后加 --accept-removals",
    )
    transaction(
        w.base,
        {
            w.lib: csv_bytes(items, LIB_COLS),
            w.one / "library_diff.txt": ("\n".join(report) + "\n").encode(),
        },
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--login", action="store_true")
    group.add_argument("--offline", action="store_true")
    group.add_argument("--import-csv", type=Path)
    for option in ("licenses", "dry-run", "no-proxy", "skip-installed", "accept-removals"):
        p.add_argument("--" + option, action="store_true")
    cli(p, run)
