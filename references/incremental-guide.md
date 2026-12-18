# 增量模式：新增游戏只分类新增部分

适用场景：之前已完成一轮完整分类（`step2/preclassification.csv` 存在且基本完整），
之后买了/领了新游戏、退款移除了游戏、或在别的机器装/卸了游戏。
不重跑全量流程，只处理与总表的差异。**总表本身就是"已分类基准"，不另设状态文件**——
上次分类过什么，总表说了算。

## 流程（六步）

```
① fetch_library.py 刷新列表    diff 报告里已能看到新增/移除
② incremental.py detect       -> step5/diff_report.txt (新增/移除/安装变化/强制重分类)
③ A 状态 (live A)             先 sync-a 读取 Steam 当前 A01-A04 (用户手工调的是权威);
                               新增已下载默认 A02, 未下载留空; apply 自动按 live 校准 (见下)
④ incremental.py fetch-info   -> 增量抓元数据 (data/info.json 缓存, 只抓缺的 appid)
⑤ 分类新增款                   元数据+名称规则直接分; 拿不准的按 methods-review.md 的
                               子代理协议批量搜索 (prepare 切批 -> 子代理 -> merge)
⑥ 汇报 -> 用户确认 -> apply    合并总表 -> build_collections -> 写前确认 -> write_steam
```

增量量通常只有几款：⑤ 不必派子代理，主会话逐款搜索更快；超过一批（25 款）再走
`prepare`/子代理流水线，协议与格式红线与步骤 3 完全一致。

## 各步要点

### 抓取（fetch_library）
- 启动时会自动解析 `steamLoginSecure` 的 JWT 有效期，快过期/已过期会警告：先 `--login` 再跑，
  否则社区页会 302 到登录页、白跑一轮。
- 在线失败时**不要静默用 `--offline` 凑合**：离线只能对账安装状态，不含未安装的已购游戏。
  实战中离线对账只报 2 款新增，实际漏了 45 款已购买未安装的——必须告诉用户并引导登录补齐。
- 页面 2026-11 又改版过（React Query `OwnedGames`），脚本已适配；若解析条数明显偏少，
  先查 `references/methods-library.md` 的改版说明，不要自己写一次性正则硬凑。

### detect
- `python scripts/incremental.py detect [appid ...]`——位置参数可强制重分类指定款
  （上次待确认的、用户点名的），其行会带上现有分类值进入批次，由子代理/搜索修正。
- 产出 `step5/new_rows.csv`（总表同 12 列格式）：新增款 A/B/C/D/E 为空；
  移除款默认保留在总表，apply --prune 才删除（留在收藏集里无害，Steam 自会忽略）。

### A 状态（以 Steam 当前收藏集 live A 为准）
A 大类（A01 正在玩 / A02 计划玩 / A03 长线常驻 / A04 暂时搁置）是用户会**经常在 Steam 客户端里
手工调整**的，**实际使用中的 A 收藏集才是唯一权威**；本地总表里的 A 只是上次同步的快照，
增量不能用它覆盖 live。

- **开头先同步 live A**：`python scripts/incremental.py sync-a [--from 备份.json]`
  读取 Steam 云存储文件（`cloud-storage-namespace-1.json`，由 local_config 定位）里
  A01-A04 的当前成员，覆盖总表对应行的 A_status，live 没有的款清空；表外 appid
  （家庭共享/试玩等不在总表里的）写入 `step2/a_extras.json`，`build_collections.py` 会并入对应 A 收藏集。
- **apply 会自动再校准一次**（内嵌同样的 live A 逻辑）：live 里有的款以 live 为准；
  live 里没有的已分类款视为用户已移出 A；新增款若已被用户手工放进 A 也以 live 为准。
  `--no-live-a` 关闭该行为；`--a-from <json>` 指定快照（例如写入前备份，用于回滚/恢复）。
- **新增游戏默认按下载状态给 A**：已下载（installed=true）→ A02 计划玩；未下载 → 留空；
  工具类（E01）不进 A；live 里已有则用 live。
- **已分类游戏卸载不清 A**（默认保留；只有 `--clear-a-on-uninstall` 才清）。
- **用户手动指定的 A 优先**：在 `new_rows.csv` / `step5/preclassification_new.csv` 改过的 A
  不会被默认规则覆盖。
- 写入前发现 A 被覆盖：用最近一次写入前备份做 `sync-a --from <备份.json>` → 重跑 build → 重写。

### fetch-info
- `api.steamcmd.net/v1/info/<appid>`，6 并发、4 次退避重试、缓存 `data/info.json` 原子写、
  只抓缓存里没有的 appid——重复跑安全。
- 标签 ID→名称映射（`data/steam_tags_map.json`，约 430 条）首次自动从
  `store.steampowered.com/tagdata/populartags/english` 抓取；拿不到时标签列保留数字 ID
  （不影响流程，子代理可按名称自行搜索）。
- `_missing`/`_http` 的款会打印警告：按名称 WebSearch 分类，仍定不了 C 的进待确认表。

### 分类与批次（prepare）
- `prepare [--size 25]` 的批次行格式与步骤 3 完全一致，子代理提示词协议直接复用
  `methods-review.md` 的 M3（含格式红线、幂等续跑、防中断）。区别只有一点：新增款没有
  "当前分类"，提示词里说明"按搜索到的事实从零打码"，输出格式不变（7 列 CSV）。
- **新增款必须逐款核对 C 类型**，尤其 C01 视觉小说 / C03 Galgame 这类容易被名称或宽泛标签
  触发的分类。实战案例：动作游戏"影之刃零"被规则标成 C01，用户直接打回。宁可多搜一次，
  也不要凭名字猜；修好后用 `incremental.py detect <appid>` 强制重分类。
- A 状态提案可以用抓取时 `OwnedGames` 里的 `playtime_forever` / `rtime_last_played` 作参考，
  但仍要以用户确认为准。

### merge / apply
- `merge`：修复规则与步骤 3 相同（竖线分隔/漏空列/值前缀/依据逗号），产出
  `step5/preclassification_new.csv` + `pending_confirmation_new.csv` + `change_report.txt`。
- `apply [--dry-run] [--prune] [--no-live-a] [--a-from 路径]`：
  - 备份总表到 `step2/backup/` 后合并：已有行覆盖（强制重分类，A 留空时保留旧 A），其余追加
  - 同步全部行的 installed 列
  - **按 live A 校准**（读 Steam 当前收藏集，见上）：覆盖/清空已有行的 A；新增款以 live 为准；
    表外 appid 写入 `step2/a_extras.json`。`--no-live-a` 关闭，`--a-from` 指定快照
  - 新增且已下载、且 live 里没有的款自动填 A02（工具类除外）
  - 待确认表同步：已确定的移除，新增的追加
  - `--prune` 同时移除已不在库中的行（默认保留仅报告）
  - 已安装但 A 为空的行会逐条列出"需指定 A"——apply 前补齐比写完再返工省事
- apply 后必须重跑 `build_collections.py`（会用 `step2/a_extras.json` 把 live A 的表外 appid 并入收藏集），
  并走步骤 4 的写前确认（Steam 退出 + 备份 + 确认）。

## 汇报模板

向用户汇报后再 apply：

- 新增 X 款（其中已安装 Y）、移除 Z 款、安装状态变化 W 款、强制重分类 V 款
- 新增款分类结果（每款一行：名称 → B/C/D/E，标注依据是元数据还是搜索）
- A 状态：live A 来源与校准结果（改 A / 清空 / 表外附加数量）；新装未在 live 中的默认 A02，未下载留空
- 待确认清单；移除款的处理方式（保留/删除）
- 确认后：sync-a -> apply -> build_collections -> 写前确认 -> write_steam
