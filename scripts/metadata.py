"""Bounded retries and expiring, versioned metadata; never treat a failed fetch as success."""

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import parsedate_to_datetime

import requests
from core import Error, atomic, encode, read, require

SOURCE = "https://api.steamcmd.net/v1/info/"
TAGS = "https://store.steampowered.com/tagdata/populartags/english"
DAY = 86400


def get(url, proxy="", **kwargs):
    with requests.Session() as s:
        s.trust_env = False
        s.headers.update({"User-Agent": "steam-collection-skill/2.0"})
        if proxy:
            s.proxies = {"http": proxy, "https": proxy}
        for i in range(4):
            delay = 2**i
            try:
                response = s.get(url, timeout=(8, 25), **kwargs)
                if response.status_code != 429 and not 500 <= response.status_code < 600:
                    return response
                retry = response.headers.get("Retry-After")
                if retry:
                    try:
                        seconds = (
                            int(retry)
                            if retry.isdigit()
                            else parsedate_to_datetime(retry).timestamp() - time.time()
                        )
                        if seconds > 60:
                            return None
                        delay = max(delay, seconds)
                    except (ValueError, TypeError, OverflowError):
                        pass
            except requests.RequestException:
                pass  # exception strings can include URLs, parameters and credentials
            if i < 3:
                time.sleep(delay)
    return None


def fresh(entry, url, days, now):
    if not isinstance(entry, dict) or entry.get("schema") != 2 or entry.get("source") != url:
        return False
    status = entry.get("status")
    ttl = DAY * days if status == "ok" else 3600 if status == "missing" else 0
    return 0 <= now - entry.get("fetched_at", 0) < ttl


def fetch_one(a, proxy):
    url = SOURCE + a
    r = get(url, proxy)
    status = r.status_code if r is not None else None
    entry = {
        "schema": 2,
        "source": url,
        "http": status,
        "fetched_at": int(time.time()),
        "status": "transient_error",
    }
    if status == 404:
        return {**entry, "status": "missing"}
    if status != 200:
        return entry
    try:
        raw = r.json()["data"]
        if not isinstance(raw, dict) or a not in raw:
            return entry
        obj = raw[a]
        if not obj:
            return {**entry, "status": "missing"}
        c, e = obj["common"], obj.get("extended") or {}
        if not isinstance(c.get("type"), str) or not c["type"]:
            return entry

        def label(v):
            return ", ".join(v) if isinstance(v, list) else str(v or "")

        def ids(k):
            v = c.get(k) or {}
            return [str(x) for x in (v.values() if isinstance(v, dict) else v)]

        return {
            **entry,
            "status": "ok",
            "type": c["type"],
            "developer": label(e.get("developer")),
            "publisher": label(e.get("publisher")),
            "genres": ids("genres"),
            "store_tags": ids("store_tags"),
        }
    except (ValueError, KeyError, TypeError, AttributeError):
        return entry


def cache(w):
    d = read(w.cache) if w.cache.exists() else {}
    require(isinstance(d, dict), "元数据缓存损坏")
    return d


def fetch(w, appids, refresh=False, days=30):
    require(days > 0, "TTL 必须大于零")
    data = cache(w)
    now = time.time()
    proxy = w.cfg["proxy"]
    tags = read(w.tags) if w.tags.exists() else {}
    if refresh or not fresh(tags, TAGS, days, now):
        r = get(TAGS, proxy)
        require(r is not None and r.status_code == 200, "获取标签映射失败；未覆盖已有数据")
        mapping = {str(x["tagid"]): x["name"] for x in r.json()}
        require(mapping and all(isinstance(n, str) and n for n in mapping.values()), "标签格式错误")
        atomic(
            w.tags,
            encode(
                {
                    "schema": 2,
                    "source": TAGS,
                    "status": "ok",
                    "fetched_at": int(now),
                    "names": mapping,
                }
            ),
        )
    todo = [a for a in appids if refresh or not fresh(data.get(a), SOURCE + a, days, now)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = {pool.submit(fetch_one, a, proxy): a for a in todo}
        for i, job in enumerate(as_completed(jobs), 1):
            data[jobs[job]] = job.result()
            if i % 50 == 0:
                atomic(w.cache, encode(data))
    atomic(w.cache, encode(data))
    missing = [a for a in appids if data[a]["status"] != "ok"]
    failed = [a for a in missing if data[a]["status"] != "missing"]
    atomic(w.cache.with_name("missing.txt"), "\n".join(missing).encode())
    print(f"元数据：更新 {len(todo)} | 缺失 {len(missing)} | 请求/解析失败 {len(failed)}")
    if failed:
        raise Error("部分请求失败；成功项已缓存，重试 fetch-info 或明确使用待确认流程")


def predict(w, rules, items, new_ids=()):
    data = cache(w)
    tags = read(w.tags) if w.tags.exists() else {}
    names = tags.get("names", {})
    result = []
    for game in items:
        a = game["appid"]
        entry = data.get(a) or {}
        valid = (
            entry.get("status") == "ok"
            and entry.get("schema") == 2
            and entry.get("source") == SOURCE + a
        )
        r = rules.classify(game, entry if valid else {}, names, a in new_ids)
        if (
            valid
            and (
                not fresh(entry, SOURCE + a, 30, time.time())
                or not fresh(tags, TAGS, 30, time.time())
            )
            and not rules.overrides.get(a, {}).get("verified")
        ):
            r.update({"是否确定": "否", "待确认原因": "缓存过期或标签映射缺失"})
        result.append(r)
    return result
