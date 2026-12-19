# 分类规则和表格（v2）

在包根运行，所有 step 目录相对于命令打印的账号数据根。

```powershell
python scripts/classify.py init
# 此时按需求编辑 step2/categories.json
python scripts/classify.py fetch-info
python scripts/classify.py run
python scripts/classify.py validate
```

- init 从 [示例](../scripts/categories.example.json) 复制起点，不会覆盖。也可用 --defs 指定 v2 JSON 或旧版数组。**运行时只读取 step2/categories.json**。docs 子命令从它重建 categories.md，不反向读取 Markdown。
- 与用户讨论提案：偏好完全自定义还是五维？根据同系列前缀、Steam 类型与厂商频次提议 B/D，通常至少 2 款才单列系列；大类过宽应删除弱标签。不要擅自重编号或复用旧编码，否则会改变已有收藏集的含义。
- version 为整数 2；categories 里 code 是唯一的大写组别加两位数字，name 以编码加空格开头。按编码排序，兜底可用 D99。不需要的可选组可省略，对应 policy 编码留空、数组置空。至少有一个 C。
- A 互斥。policy.mode=live 允许用户手动清空、保留未安装款和表外 A，增量从当前 Steam 读取。strict 要求每个已安装非工具有且仅有一个 A，未安装留空，不接受表外 A。全量已安装缺省用 default，增量新增已安装用 new_installed。工具识别优先，清 A，C 只保留 tool_types。
- B 的 keywords/exclude 对规范化标题匹配，拉丁字母数字用边界；中文用有辨识度的多字词。C 的 tags 是核心标签，weak 是候选，只有弱标签不足以确定；genres 将数字流派映射为标签。D 的 vendors 匹配开发/发行商，没命中走 vendor_default。E 由 types（小写内容类型）或 keywords 判定，支持 exclude。
- overrides 按 appid 给出 set（替换）、add（并入）、remove（最后排除）；A 只允许 set 一个值或清空。evidence 必填，verified 为 true 表示已核对。例：

```json
{"42":{"add":{"C":["C10"]},"remove":{"C":["C07"]},"verified":true,"evidence":"人工核对玩法，补充解谜标签"}}
```

- 元数据来源为第三方 api.steamcmd.net 和 Steam 标签接口，会发送待查 appid。成功缓存 30 天，明确缺失 1 小时，请求失败下次重试；--refresh 强制刷新。失败时查看 data/missing.txt。run 可离线使用已有缓存；没有可靠证据的进待确认。run --replace 会重算整表，先 --dry-run，已有表优先增量。
- step2/preclassification.csv 只含确定行，列：appid,name,installed,A_status,B_series,C_types,D_vendors,E_other,判断依据,标签,查询来源,是否确定。分号分隔代码，空值为空字符串，不用横线。pending_confirmation.csv 仅含否，另有待确认原因。两表 appid 不重叠，合计须覆盖库存。validate 遇到非法数据返回非零；build 还要求待确认为零。
