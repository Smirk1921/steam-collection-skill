# 实战踩坑清单（遇到异常先查这里）

全部来自真实执行一次"四步全流程"的记录，按步骤分组。

## 步骤1 抓取

| 问题 | 现象 | 解法 |
|---|---|---|
| 游戏详情隐私非公开 | 社区 games 页 302 到登录页；Web API 即使有 key 也返回 0 条 | 用 Cookie（浏览器控制登录提取 steamLoginSecure 是最顺滑的方式）；或建议用户把"游戏详情"改公开 |
| 社区页改版 | 页面 200 且已登录但按旧正则抓到 0 条 | 2025 改版后 `rgGames` 没了，改用内嵌 React Query JSON；2026-11 再改版后要取 `"queryKey":["OwnedGames"` 的 `data` 数组（元素带 `family_shared`），两种旧结构保留为降级分支 |
| Cookie 过期 | 社区 games 页 302 到登录页；新登录后仍提示非公开 | `fetch_library.py` 启动会自动解析 JWT `exp` 并预警（<7 天）。看到警告先 `--login`；登录时勾「记住我」，否则可能只有约 1 天有效期 |
| 离线对账漏游戏 | `--offline` 只看到 2 款新增，实际有 45 款已购未安装 | 离线模式只刷新安装状态、不含未安装游戏；必须向用户说明并引导 `--login`，不能当完整列表进步骤2 |
| 把缓存当所有权 | `librarycache` 目录有 2479 个 appid、真实库存约 1000 | librarycache / localconfig.vdf 不是所有权来源（后者还可能 gzip 压缩）；所有权只认 Web API 或社区页 |
| 非可收藏内容混入 | 好友通行证（Friend's Pass）、Demo、试玩版进了分类表 | 脚本按名称自动过滤（Friend's Pass/好友通行证/Demo/试玩），也可在 `local_config.json` 的 `non_game_appids` 追加 |
| 个人资料装饰品混入 | 解析出 appid 0 / 商城物品 | 过滤 appid 0；`store_url_path` 必须以 `app/` 开头；name 字符集排除 `\` 和 `"` 防跨嵌套误抓 |
| Playwright goto 超时 | 打开社区页 45s 超时但网络正常 | 默认等 `load` 事件被慢资源卡死；改 `wait_until="domcontentloaded"` |
| playwright 装不上 | pip 卡死无输出 | 国内环境：直连清华镜像 **不要套代理**（`pip install playwright -i https://pypi.tuna.tsinghua.edu.cn/simple`）；代理只需给浏览器/请求用 |
| SSL error / EOF | 请求偶发 `SSLEOFError` | 代理节点抖动，脚本带指数退避重试即可 |
| 游戏详情页区域不可用 | 商店页返回"区域不可用" | 换 steamdb 或搜索引擎核实 |
| 228980 之类的条目 | manifest 里有 Steamworks Common Redistributables | 系统组件维护一个过滤名单；"有 manifest 但无所有权"的条目（家庭共享残留）只报告不写入 |
| 主会话工具也被限流 | agent 自己的 WebSearch 报 concurrency exceeded | 子代理占满并发时主会话的网络工具同样受限；错峰做自己的搜索 |

## 步骤2 预分类

| 问题 | 现象 | 解法 |
|---|---|---|
| Steam 标签泛滥 | 大量游戏 C 类型 6+ 个、明显不符（动作 FPS 被标"模拟经营+开放世界+战棋"） | 预分类只求覆盖不求精准；步骤3 复核才是质量主力 |
| 兜底类不在最后 | "其他"类排在中间，收藏集列表难看 | 编号规范：兜底用大类内最大号（D99）并与主编号留空档；主编号连续 |
| 编号空位 | 删除/新增类目后 D42 空缺 | 重编号时**单次映射**（43→42, 44→43 … 同一遍扫描），严禁顺序替换（会链式覆盖）；注意 `'D43'.isdigit()` 是 False，要取 `x[1:]` 再判 |
| 新增类目忘同步 | 部分脚本用旧编号 | 类目定义、规则文件、生成脚本的 NAMES/ORDER 三处必须同一提交里改完 |

## 步骤3 复核

| 问题 | 现象 | 解法 |
|---|---|---|
| 子代理并发上限 | 第 3 个子代理被杀（user concurrency limit exceeded） | 实测上限 2；先双发试探，被拒就回落双路流水线：完成一个立刻补派下一个 |
| 子代理写错分隔符 | 结果文件用 `\|` 而不是逗号；merge 全部漏接 | merge 前跑格式校验脚本（见 methods-review.md），竖线行按 `\|` 重组 |
| 子代理漏空列 | 6 列/5 列行，空值列被省略 | 校验脚本按模式补齐（6 列补 B、5 列补 E+是否确定） |
| 子代理加值前缀 | 字段是 `C=C06;C13` 而不是 `C06;C13` | 校验脚本剥离 `B=`/`C=`/`D=`/`E=` 前缀；`-` 转 `` |
| 子代理上下文爆炸 | 同一批次固定位置崩溃（Model returned no text） | 该批拆两半；提示词加护栏（WebFetch 每款 1 次失败即弃、禁重试、禁中途总结） |
| 子代理中断 | 进程被杀/超时 | 提示词要求每 5 款重写一次结果文件（增量保存）；重派同一批即可续跑 |
| 服务商过载 | Start Plan is busy / quota limit | 等几分钟重试；个别顽固款由主会话亲自搜索兜底 |
| 结果行数对不上 | merge 覆盖数 < 批次总数 | 逐项诊断：未知 appid / 短行 / 列数异常，分类修复后再 merge |

## 步骤4 写入

| 问题 | 现象 | 解法 |
|---|---|---|
| Steam 未退净 | 守卫 REFUSE | 托盘里 steamwebhelper/steamservice 也要退；守卫三重检测（进程/注册表/tasklist） |
| 写入后收藏集消失/不显示 | key 重复或 JSON 非法被客户端忽略 | 写入前双重 json 校验 + key 去重断言；用备份回滚重写 |
| 长期会话过期 | 数月后 Cookie 失效 | 重新跑一次浏览器登录流程 |

## 增量模式

| 问题 | 现象 | 解法 |
|---|---|---|
| 新装游戏没有 A 状态 | "计划玩"收藏集里找不到刚下载的游戏 | 默认规则：新增且已下载 → apply 自动填 A02；要"正在玩"等其他状态，merge 前改 new_rows.csv 或 merge 后改 preclassification_new.csv 的 A_status，apply 不覆盖手填值 |
| 卸载后 A 状态还在 | 未安装游戏仍出现在状态收藏集 | 默认设计如此（不改已分类游戏的 A）；确需清理时 apply 加 `--clear-a-on-uninstall` |
| 新款查不到元数据 | steamcmd 返回 _missing/无 store_tags（测试款/区域限制） | 按名称 WebSearch 分类；仍定不了 C 的进待确认表，不硬编 |
| 标签列是数字 ID | steamcmd 的 store_tags 是 id，批次行不可读 | fetch-info 首次自动抓 populartags 生成 data/steam_tags_map.json 并转换；抓不到（需代理）时保留 ID，子代理按名称自行搜索 |
| 移除的游戏还在收藏集里 | 退款/移除的款仍出现在 Steam 收藏集成员里 | 无害（Steam 忽略不存在的 appid）；要彻底清掉用 `apply --prune` |
| 重复跑增量产生重复行 | 同一 appid 追加两次 | 不会：apply 按 appid 覆盖/追加去重；总表是唯一基准，不设独立 state 文件 |
| 名称/标签误判视觉小说 | 动作游戏"影之刃零"被规则标成 C01 视觉小说，用户打回 | 新增款的 C 分类必须逐款核对，尤其 C01 视觉小说 / C03 Galgame 这类按名称或宽泛标签触发的；拿不准就搜索，不要凭名字猜。修正后用 `incremental.py detect <appid>` 强制重分类 |

## 通用

- 一切覆盖写操作前先备份（旧表/目标文件），时间戳命名
- 产出 CSV 统一 UTF-8 with BOM（Excel 友好）；agent 内部处理时记得 `utf-8-sig` 读取
- 每一步完成后**停下来汇报等确认**，不要自作主张连跑
