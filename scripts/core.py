"""Shared configuration, lossless CSV/JSON I/O and per-account transactions."""

import base64
import csv
import errno
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
OFFSET = 76561197960265728
LIB_COLS = ["appid", "name", "store_url", "installed"]
FIELDS = {"A": "A_status", "B": "B_series", "C": "C_types", "D": "D_vendors", "E": "E_other"}
COLS = ["appid", "name", "installed", *FIELDS.values(), "判断依据", "标签", "查询来源", "是否确定"]
PENDING = COLS + ["待确认原因"]


class Error(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Error(message)


def number(value):
    s = str(value)
    require(re.fullmatch(r"[1-9][0-9]{0,9}", s) and int(s) < 2**32, "无效的正整数 ID")
    return s


def unique(pairs):
    out = {}
    for k, v in pairs:
        require(k not in out, "JSON 含重复键")
        out[k] = v
    return out


def decode(data):
    try:
        return json.loads(
            data,
            object_pairs_hook=unique,
            parse_constant=lambda _: require(False, "JSON 非有限数字"),
        )
    except json.JSONDecodeError as e:
        raise Error(f"无效 JSON: 第 {e.lineno} 行，第 {e.colno} 列") from None


def read(path):
    try:
        return decode(path.read_bytes())
    except Error as e:
        raise Error(f"{path.name}: {e}") from None


def encode(obj):
    return (
        json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fingerprints(paths):
    return {k: sha(p.read_bytes()) if p.exists() else None for k, p in paths.items()}


def config():
    path = Path(os.environ.get("STEAM_COLLECTION_CONFIG", HERE / "local_config.json"))
    cfg = read(path) if path.exists() or "STEAM_COLLECTION_CONFIG" in os.environ else {}
    require(isinstance(cfg, dict), "配置必须是 JSON 对象")
    for k in ("steam_login_secure", "steam_api_key"):
        require(not cfg.pop(k, None), "请移除配置中的登录凭据，用临时浏览器登录或进程环境变量")
    env = {
        "steamid32": "STEAM_ID32",
        "steamid64": "STEAM_ID64",
        "steam_root": "STEAM_ROOT",
        "proxy": "STEAM_PROXY",
        "collection_id_salt": "COLLECTION_ID_SALT",
    }
    require(
        all(k in env or k.startswith("_") or k == "non_game_appids" for k in cfg),
        "未知配置字段，请对照 v2 模板，以数字 ID 替代 vanity",
    )
    for k, v in env.items():
        cfg[k] = os.environ.get(v, cfg.get(k, ""))
        require(isinstance(cfg[k], str), f"{k} 必须为字符串")
    sid = cfg["steamid32"]
    if cfg["steamid64"]:
        raw = cfg["steamid64"]
        require(re.fullmatch("[0-9]{17}", raw), "无效 SteamID64")
        other = number(int(raw) - OFFSET)
        require(not sid or sid == other, "SteamID32 和 SteamID64 不一致")
        sid = other
    require(sid, "请配置 steamid32 或 steamid64")
    cfg["steamid32"] = number(sid)
    cfg["steamid64"] = str(OFFSET + int(sid))
    if cfg["proxy"]:
        p = urlsplit(cfg["proxy"])
        require(
            p.scheme in ("http", "https")
            and p.hostname
            and p.port
            and p.username is None
            and not p.query
            and not p.fragment
            and p.path in ("", "/"),
            "代理必须为不带凭据的 http(s)://host:port",
        )
    if cfg["steam_root"]:
        require(Path(cfg["steam_root"]).is_absolute(), "steam_root 必须为绝对路径")
    ids = cfg.get("non_game_appids", [])
    require(isinstance(ids, list), "non_game_appids 必须为数组")
    cfg["non_game_appids"] = [number(x) for x in ids]
    return cfg


def steam_root(cfg):
    root = cfg["steam_root"]
    if not root and sys.platform == "win32":
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            root = winreg.QueryValueEx(key, "SteamPath")[0]
    require(
        root and Path(root).is_absolute() and Path(root).is_dir(), "请指定已存在的 Steam 根目录"
    )
    return Path(root).resolve()


def target(cfg):
    root = steam_root(cfg)
    path = (
        root
        / "userdata"
        / cfg["steamid32"]
        / "config"
        / "cloudstorage"
        / "cloud-storage-namespace-1.json"
    )
    require(
        path.resolve() == path and path.is_file(),
        "目标账号的 Steam 文件不存在或路径重定向，请检查 userdata/<SteamID32>",
    )
    return path


def cid(code, cfg):
    # Only an explicitly supplied legacy salt opts into the v1 namespace.
    salt = cfg["collection_id_salt"]
    raw = (
        salt + ":" + code if salt else "steam-collection:v2:" + cfg["steamid32"] + ":" + code
    ).encode()
    digest = hashlib.sha1(raw, usedforsecurity=False) if salt else hashlib.sha256(raw)
    return "uc-" + base64.b64encode(digest.digest()[:9]).decode()


@dataclass
class Workspace:
    base: Path
    cfg: dict

    def __post_init__(self):
        self.one, self.two, self.three, self.four, self.five = [
            self.base / f"step{i}" for i in range(1, 6)
        ]
        self.lib = self.one / "steam_library.csv"
        self.rules = self.two / "categories.json"
        self.table = self.two / "preclassification.csv"
        self.pending = self.two / "pending_confirmation.csv"
        self.extras = self.two / "a_extras.json"
        self.live = self.two / "a_baseline.json"
        self.cache = self.base / "data" / "info.json"
        self.tags = self.base / "data" / "steam_tags_map.json"
        self.sources = {
            "library": self.lib,
            "rules": self.rules,
            "table": self.table,
            "pending": self.pending,
            "extras": self.extras,
            "live": self.live,
        }
        self.account = self.cfg["steamid32"]

    @classmethod
    def load(cls):
        cfg = config()
        default = (
            Path(
                os.getenv("LOCALAPPDATA")
                or os.getenv("XDG_DATA_HOME")
                or Path.home() / ".local" / "share"
            )
            / "SteamCollection"
        )
        home = Path(os.environ.get("STEAM_COLLECTION_HOME", default))
        require(
            home.is_absolute() and not home.resolve().is_relative_to(HERE.parent),
            "数据目录需为发布包外的绝对路径",
        )
        base = home.resolve() / cfg["steamid32"]
        require(base.resolve() == base, "账号运行目录不可为重定向路径")
        return cls(base, cfg)

    def snapshot(self):
        return {"account": self.account, **fingerprints(self.sources)}


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        require(tmp.read_bytes() == data, "临时文件校验失败")
        os.replace(tmp, path)
    except OSError as e:
        if e.errno == errno.EXDEV:
            raise Error(
                f"{path.parent} 不支持同目录原子替换，已停止。"
                "若为账号数据目录，请检查目录重定向或将 STEAM_COLLECTION_HOME 指向本地磁盘"
            ) from None
        raise
    finally:
        tmp.unlink(missing_ok=True)


def transaction(base, changes):
    """Stage and back up all files. A crash leaves a recovery marker, not a usable mixed state."""
    marker = base / ".incomplete.json"
    require(not marker.exists(), "上次写入未完成，请先按 .incomplete.json 恢复")
    before = {p: p.read_bytes() if p.exists() else None for p in changes}
    backup = base / "backup" / uuid.uuid4().hex
    info = {}
    for p, old in before.items():
        rel = p.relative_to(base)
        if old is not None:
            atomic(backup / rel, old)
        info[str(rel)] = sha(old) if old is not None else None
    atomic(marker, encode({"backup": str(backup), "before": info}))
    written = []
    try:
        for p, data in changes.items():
            atomic(p, data)
            written.append(p)
        require(all(p.read_bytes() == data for p, data in changes.items()), "回读校验失败")
    except BaseException:
        for p in reversed(written):
            if before[p] is None:
                p.unlink(missing_ok=True)
            else:
                atomic(p, before[p])
        marker.unlink()
        raise
    marker.unlink()


@contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        f = path.open("x")
    except FileExistsError:
        raise Error(f"操作已锁定，请先检查是否有进程正在使用 {path}") from None
    try:
        with f:
            f.write(str(os.getpid()))
        yield
    finally:
        path.unlink(missing_ok=True)


def cli(parser, run):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser.allow_abbrev = False
    args = parser.parse_args()
    try:
        w = Workspace.load()
        print("数据目录:", w.base)
        with lock(w.base / ".lock"):
            require(
                not (w.base / ".incomplete.json").exists(),
                "发现中断的事务，先检查 .incomplete.json",
            )
            if w.lib.is_file():
                print("当前库存:", w.lib, "| SHA256:", sha(w.lib.read_bytes()))
            run(w, args)
    except (Error, OSError, csv.Error) as e:
        parser.exit(2, f"ERROR: {e}\n")
    except (TypeError, KeyError, ValueError, AttributeError, IndexError, OverflowError) as e:
        parser.exit(2, f"ERROR: 输入结构或编码错误 ({type(e).__name__})，检查配置与文件格式\n")


def csv_bytes(rows, fields):
    f = io.StringIO(newline="")
    wr = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
    wr.writeheader()
    wr.writerows(rows)
    return f.getvalue().encode("utf-8-sig")


def index(rows):
    data = {}
    for row in rows:
        a = number(row["appid"])
        require(a not in data, f"重复 appid: {a}")
        require(
            row["name"].strip() and row["installed"] in ("true", "false"),
            f"{a}: 名称为空或 installed 非法",
        )
        data[a] = row
    return data


def rows(path, fields=COLS):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        require(
            reader.fieldnames and sorted(reader.fieldnames) == sorted(fields),
            f"{path.name}: 表头应为 {','.join(fields)}",
        )
        out = list(reader)
    require(
        all(None not in r and None not in r.values() for r in out), f"{path.name}: CSV 缺列/多列"
    )
    index(out)
    return out


def library(w):
    items = index(rows(w.lib, LIB_COLS))
    require(items, "库存不能为空")
    return items
