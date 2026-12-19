"""One versioned rule document shared by classification, review and export."""

import re
import unicodedata

from core import (
    COLS,
    FIELDS,
    PENDING,
    csv_bytes,
    encode,
    index,
    library,
    number,
    read,
    require,
    rows,
    transaction,
)


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold().replace("’", "'")


def matches(word, text):
    word = normalize(word)
    # CJK titles don't use spaces. Latin names must not match a fragment of another word.
    edge = r"[a-z0-9]"
    left = r"(?<![a-z0-9])" if re.match(edge, word) else ""
    right = r"(?![a-z0-9])" if re.match(edge, word[-1]) else ""
    return bool(re.search(left + re.escape(word) + right, normalize(text)))


def words(values):
    require(
        isinstance(values, list) and all(isinstance(x, str) and x.strip() for x in values),
        "规则值需为非空字符串数组",
    )
    require(len(set(values)) == len(values), "规则数组有重复项")
    return values


def codes(row, group):
    val = row[FIELDS[group]]
    return words(val.split(";")) if val else []


class Rules:
    def __init__(self, data):
        require(
            isinstance(data, dict)
            and set(data) == {"version", "policy", "categories", "overrides", "genres"}
            and type(data["version"]) is int
            and data["version"] == 2,
            "需使用 v2 categories.json",
        )
        require(isinstance(data["categories"], list) and data["categories"], "类目不能为空")
        self.defs = {}
        for item in data["categories"]:
            code = item["code"]
            require(
                re.fullmatch("[ABCDE][0-9]{2}", code) and code not in self.defs,
                "类目代码重复或非法",
            )
            require(
                item["name"].startswith(code + " ")
                and item["name"][4:].strip()
                and len(item["name"].splitlines()) == 1,
                f"{code}: 名称应以编码和空格开头",
            )
            allowed = {
                "A": set(),
                "B": {"keywords", "exclude"},
                "C": {"tags", "weak"},
                "D": {"vendors"},
                "E": {"types", "keywords", "exclude"},
            }[code[0]]
            require(set(item) - {"code", "name"} <= allowed, f"{code}: 规则字段错误")
            for field in allowed:
                words(item.get(field, []))
            self.defs[code] = item
        require(any(c.startswith("C") for c in self.defs), "至少需要一个 C 类型")
        self.defs = dict(sorted(self.defs.items()))
        self.policy = data["policy"]
        require(
            set(self.policy)
            == {"mode", "default", "new_installed", "tool", "tool_types", "vendor_default"}
            and self.mode in ("strict", "live"),
            "无效 policy",
        )
        for k, g in (
            ("default", "A"),
            ("new_installed", "A"),
            ("tool", "E"),
            ("vendor_default", "D"),
        ):
            v = self.policy[k]
            require(
                isinstance(v, str) and (not v or (v in self.defs and v.startswith(g))),
                f"无效 policy.{k}",
            )
        if any(c.startswith("A") for c in self.defs):
            require(
                self.policy["default"] and self.policy["new_installed"], "有 A 类须指定默认状态"
            )
        self.check_codes(words(self.policy["tool_types"]), "C")
        require(
            not self.policy["tool"] or self.policy["tool_types"], "启用工具识别时须指定工具 C 类"
        )
        self.genres = data["genres"]
        require(
            isinstance(self.genres, dict)
            and all(
                k.isdigit() and isinstance(v, str) and v.strip() for k, v in self.genres.items()
            ),
            "无效 genres",
        )
        self.overrides = data["overrides"]
        require(isinstance(self.overrides, dict), "无效 overrides")
        for a, rule in self.overrides.items():
            number(a)
            require(
                set(rule) <= {"set", "add", "remove", "evidence", "verified"}
                and type(rule.get("verified", False)) is bool
                and isinstance(rule.get("evidence"), str)
                and rule["evidence"].strip(),
                f"{a} 人工规则缺依据或字段错误",
            )
            for op in ("set", "add", "remove"):
                for g, values in rule.get(op, {}).items():
                    require(
                        g in FIELDS and (g != "A" or (op == "set" and len(values) <= 1)),
                        f"{a} 覆盖组别非法",
                    )
                    self.check_codes(words(values), g)

    @property
    def mode(self):
        return self.policy["mode"]

    def check_codes(self, values, group):
        require(
            all(c in self.defs and c.startswith(group) for c in values), f"未知或错组 {group} 类目"
        )

    def tool(self, row):
        return bool(self.policy["tool"]) and self.policy["tool"] in codes(row, "E")

    def status(self, row, new=False):
        if self.tool(row):
            row["A_status"] = ""
            row["C_types"] = ";".join(self.policy["tool_types"])
        elif row["installed"] == "true":
            if not row["A_status"] and (new or self.mode == "strict"):
                row["A_status"] = self.policy["new_installed" if new else "default"]
        elif self.mode == "strict" or new:
            row["A_status"] = ""

    def validate(self, row):
        for g in FIELDS:
            self.check_codes(codes(row, g), g)
        a = row["A_status"]
        require(len(codes(row, "A")) <= 1, f"{row['appid']}: A 不互斥")
        if self.tool(row):
            require(
                not a and set(codes(row, "C")) == set(self.policy["tool_types"]),
                f"{row['appid']}: 工具的 A/C 非法",
            )
        elif self.mode == "strict" and self.policy["default"]:
            require(bool(a) == (row["installed"] == "true"), f"{row['appid']}: A 与安装状态不符")
        require(row["是否确定"] in ("是", "否"), "是否确定必须为是/否")
        if row["是否确定"] == "是":
            require(
                row["C_types"] and row["判断依据"].strip() and row["查询来源"].strip(),
                f"{row['appid']}: 缺 C、依据或来源",
            )
        else:
            require(row.get("待确认原因", "").strip(), f"{row['appid']}: 待确认无原因")

    def classify(self, game, meta, tags, new=False):
        a = game["appid"]
        result = {g: [] for g in FIELDS}
        name = game["name"]
        text = " | ".join(meta.get(k) or "" for k in ("developer", "publisher"))
        typ = (meta.get("type") or "").casefold()
        labels = list(
            dict.fromkeys(
                [tags.get(str(t), str(t)) for t in meta.get("store_tags", [])]
                + [self.genres[str(t)] for t in meta.get("genres", []) if str(t) in self.genres]
            )
        )
        strong = False
        for code, d in self.defs.items():
            g = code[0]
            if g in ("B", "E"):
                hit = typ in [t.casefold() for t in d.get("types", [])] or any(
                    matches(k, name) for k in d.get("keywords", [])
                )
                hit = hit and not any(matches(k, name) for k in d.get("exclude", []))
            elif g == "C":
                hit = bool(set(labels).intersection(d.get("tags", [])))
                strong |= hit
                hit = hit or bool(set(labels).intersection(d.get("weak", [])))
            elif g == "D":
                hit = any(matches(k, text) for k in d.get("vendors", []))
            else:
                continue
            if hit:
                result[g].append(code)
        rule = self.overrides.get(a, {})
        for g in FIELDS:
            val = rule.get("set", {}).get(g, result[g])
            result[g] = sorted(
                (set(val) | set(rule.get("add", {}).get(g, [])))
                - set(rule.get("remove", {}).get(g, []))
            )
        if not result["D"] and self.policy["vendor_default"]:
            result["D"] = [self.policy["vendor_default"]]
        row = {k: game[k] for k in ("appid", "name", "installed")}
        row.update({f: ";".join(result[g]) for g, f in FIELDS.items()})
        if not new and game["installed"] == "true" and not row["A_status"]:
            row["A_status"] = self.policy["default"]
        self.status(row, new)
        ok = bool(
            row["C_types"]
            and (rule.get("verified") or (typ and (strong or self.tool(row)) and not rule))
        )
        source = "steamcmd" if meta.get("type") else "无有效元数据"
        if rule:
            source += " + 人工规则"
        row.update(
            {
                "判断依据": f"type={typ} | dev={meta.get('developer') or ''} | pub={meta.get('publisher') or ''} | "
                + rule.get("evidence", ""),
                "标签": ";".join(labels),
                "查询来源": source,
                "是否确定": "是" if ok else "否",
            }
        )
        if not ok:
            row["待确认原因"] = "缺少有效元数据、核心类型证据或人工核实"
        self.validate(row)
        return row

    def markdown(self):
        lines = ["# 类目（自动生成，编辑 categories.json）", "", f"A 模式：{self.mode}", ""]
        for d in self.defs.values():
            label = "；".join(
                f"{k}: {', '.join(v)}" for k, v in d.items() if k not in ("code", "name")
            )
            lines.append(f"- {d['name']}　{label}")
        return ("\n".join(lines) + "\n").encode()


def tables(w, rules):
    pre = rows(w.table)
    pend = rows(w.pending, PENDING)
    require(
        all(r["是否确定"] == "是" for r in pre) and all(r["是否确定"] == "否" for r in pend),
        "确定/待确认分表错误",
    )
    allrows = pre + pend
    index(allrows)
    for r in allrows:
        rules.validate(r)
    return allrows


def split(items):
    return [r for r in items if r["是否确定"] == "是"], [r for r in items if r["是否确定"] == "否"]


def compare(items, lib, allow_removed=False):
    mapped = index(items)
    require(
        lib.keys() <= mapped.keys() and (allow_removed or mapped.keys() == lib.keys()),
        "库存与分类表 appid 不守恒；请先增量更新或明确处理已移除项",
    )
    for a, r in lib.items():
        require(
            all(mapped[a][k] == r[k] for k in ("name", "installed")),
            f"{a}: 名称或安装状态已变化，请增量同步",
        )


def extras(w, rules, items):
    data = read(w.extras) if w.extras.exists() else {}
    check_extras(data, rules, items)
    return data


def check_extras(data, rules, items):
    seen = set(index(items))
    require(isinstance(data, dict) and (not data or rules.mode == "live"), "严格模式不允许表外 A")
    for c, ids in data.items():
        rules.check_codes([c], "A")
        require(isinstance(ids, list), "表外 A 须为数组")
        for a in ids:
            a = number(a)
            require(a not in seen, "表外 A 重复或与表内冲突")
            seen.add(a)


def save_tables(w, rules, items, extra, snapshot, dry=False, allow_removed=False, live=None):
    compare(items, library(w), allow_removed)
    for r in items:
        rules.validate(r)
    check_extras(extra, rules, items)
    pre, pend = split(items)
    require(w.snapshot() == snapshot, "数据已变化，重新执行")
    print(
        f"确定 {len(pre)} | 待确认 {len(pend)} | A 模式 {rules.mode} | 已安装非工具无 A {sum(r['installed'] == 'true' and not rules.tool(r) and not r['A_status'] for r in items)}"
    )
    if not dry:
        transaction(
            w.base,
            {
                w.table: csv_bytes(pre, COLS),
                w.pending: csv_bytes(pend, PENDING),
                w.extras: encode(extra),
                **({w.live: encode(live)} if live is not None else {}),
                w.two / "categories.md": rules.markdown(),
            },
        )
