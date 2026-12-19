# Steam 游戏库收藏集分类 · Steam Collection Skill

把 Steam 游戏库按游玩状态、系列、玩法、厂商、工具等维度整理成收藏集。适合首次整理和只处理新增游戏的增量更新。可以停在 CSV 或写入预览；没有确认计划时不会写入 Steam。

**v2 改变了工作目录、复核格式和写入方式。** 已有用户先看 [迁移与排错](references/pitfalls.md)。新手看 [纯文本说明](使用说明-新手版.txt)，AI 助手读 [SKILL.md](SKILL.md)。

## 快速开始

```powershell
git clone https://github.com/Smirk1921/steam-collection-skill.git
cd steam-collection-skill
python -m pip install -r requirements.txt
$env:STEAM_ID32 = '替换为你的数字账号ID'
```

使用 Python 3.11+。也可设置 STEAM_ID64；同时提供时必须指向同一账号。实名、昵称和社区自定义链接不能替代数字 ID。可从 scripts/local_config.template.json 复制非敏感配置到 scripts/local_config.json，或以 STEAM_COLLECTION_CONFIG 指定包外配置文件。环境变量 STEAM_ROOT、STEAM_PROXY、STEAM_ID32、STEAM_ID64、COLLECTION_ID_SALT 优先。

- **交给助手**：让它阅读本目录的 SKILL.md，例如「按这个技能整理我的 Steam 游戏库，先只出分类和差异，不写入」。可将干净发行包以 steam-collection 为目录名放进支持 Agent Skills 的技能目录，例如 Codex 的 ~/.codex/skills/ 或 Claude Code 的 ~/.claude/skills/。dsh、ZCode 也可直接让助手读取本文件夹。不要复制带个人配置的工作目录。
- **数据位置**：每个命令打印账号目录。Windows 默认 %LOCALAPPDATA%/SteamCollection/<SteamID32>，其他平台默认 XDG_DATA_HOME 或 ~/.local/share 下的 SteamCollection/<SteamID32>。STEAM_COLLECTION_HOME 可指定包外绝对父目录。step1–step5、缓存、历史和备份均在账号目录，不在仓库。
- **私密游戏详情**：安装 `python -m pip install -r requirements-browser.txt`，使用 fetch_library.py --login 在临时浏览器里手动登录。支持已安装的 Edge、Chrome 或 Playwright Chromium。也可导入 CSV，不需要提供登录信息。可选 Web API key 只从进程变量 STEAM_API_KEY 读取。
- **平台**：CSV、分类和复核可脱离 Steam 运行。实际写入/恢复只支持 Windows；多账号按 ID32 明确选择。写入守卫不支持强制绕过。

## 命令路线

| 阶段 | 操作与说明 |
|---|---|
| 1 库存 | [抓取或导入](references/methods-library.md)：`python scripts/fetch_library.py --import-csv "库存.csv"`，或去掉导入参数在线获取。核对总数与移除项。 |
| 2 分类 | [初始化与规则](references/categories-guide.md)：依次运行 `python scripts/classify.py init`、编辑 step2/categories.json、`fetch-info`、`run`、`validate`。离线跳过 fetch-info，证据不足的条目待确认。 |
| 3 复核 | [批次协议](references/methods-review.md)：`python scripts/review_tools.py prepare` → 核实并填写 JSON → merge → 审核差异 → apply。 |
| 4 构建 | `python scripts/build_collections.py` → `python scripts/write_steam.py plan`。核对账号、受影响收藏集、成员变动和备份位置。 |
| 确认后写入 | [写入与恢复](references/write-guide.md)：退出 Steam，单独执行 `python scripts/write_steam.py apply --confirm <已审核计划的SHA256>`。restore 也只生成计划。 |
| 日常更新 | [增量](references/incremental-guide.md)：刷新库存并核对后运行 `python scripts/incremental.py detect`；只处理新增、待确认或显式指定的游戏。 |

默认按确定性 ID 管理自己的静态集合，保留收藏夹、隐藏、动态以及其他手建集合。A 状态默认以 Steam 手工调整为准，严格安装模式可选。所有脚本可用 --help；不要将旧版命令拼接到新版流程中。

## 开发验证

```powershell
python -m pip install -r requirements-dev.txt
python -m ruff check scripts tests
python -m ruff format --check scripts tests
python -m pytest -q
```

离线测试使用模拟库存、临时文件和故障注入；不需要真实游戏库或在线账号。详见 [更新日志](CHANGELOG.md)。

## 免责声明

- 本任务包按现状提供，采用 [MIT 许可](LICENSE)，与 Valve/Steam 无关联，亦未获其认可。
- 写入通过非官方方式修改本地 cloud-storage-namespace-1.json。客户端版本和云同步可能影响结果。保留备份，启动后人工核对；恢复会覆盖整个文件。
- 请遵守 Steam 服务条款，控制访问频率。联网获取元数据会将 appid 发至第三方 api.steamcmd.net；委托联网复核时仅传必要的游戏信息。不要上传个人配置、账号目录、会话或备份。
