import json

import pytest
from core import HERE, LIB_COLS, Workspace, atomic, csv_bytes, encode, read
from rules import Rules, save_tables


def game(a="10", installed="true", name="Portal"):
    return {
        "appid": a,
        "name": name,
        "store_url": f"https://store.steampowered.com/app/{a}",
        "installed": installed,
    }


def entry(ident, ids=(), **data):
    key = "user-collections." + ident
    inner = {"id": ident, "name": ident, "added": list(ids), "removed": [], **data}
    return [key, {"key": key, "value": json.dumps(inner)}]


@pytest.fixture
def w(tmp_path):
    root = tmp_path / "Fake Steam"
    cfg = {"steam_root": str(root), "steamid32": "17", "collection_id_salt": "", "proxy": ""}
    ws = Workspace(tmp_path / "runtime" / "17", cfg)
    ws.cloud = (
        root / "userdata" / "17" / "config" / "cloudstorage" / "cloud-storage-namespace-1.json"
    )
    atomic(
        ws.cloud,
        encode(
            [
                entry("favorite", [1]),
                entry("hidden", [2]),
                entry("manual", [3]),
                entry("dynamic", filterSpec={"a": 1}),
                ["user-collectionsX", {"key": "user-collectionsX"}],
                ["settings", {"key": "settings", "value": "ok"}],
            ]
        ),
    )
    atomic(ws.rules, (HERE / "categories.example.json").read_bytes())
    lib = [game(), game("20", "false", 'test, "quoted" | 游戏')]
    atomic(ws.lib, csv_bytes(lib, LIB_COLS))
    rules = Rules(read(ws.rules))
    items = [
        rules.classify(r, {"type": "Game", "genres": ["1"], "developer": "Valve"}, {}, True)
        for r in lib
    ]
    save_tables(ws, rules, items, {}, ws.snapshot())
    return ws
