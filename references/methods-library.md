# 获取库存

配置用数字 SteamID32 或 SteamID64。网络请求一律使用由数字 ID 生成的账号路径；若跳到自定义 URL，必须从页面核对数字身份。不要用昵称猜账号。

- `python scripts/fetch_library.py`：有进程环境变量 STEAM_API_KEY 时优先 Web API，再尝试公开社区 games 页面。只解析有结构的所有权数据。若返回不完整、错误账号或页面结构改变，停止并考虑导入 CSV。
- `python scripts/fetch_library.py --login`：临时 Edge、Chrome 或 Playwright Chromium，由用户在官方页面手动登录。脚本仅在该浏览器上下文内读页面，不提取或保存 Cookie。加 --licenses 仅比较当前可见许可页和名称，不代表完整许可，也不扩充库存。
- `python scripts/fetch_library.py --import-csv "完整路径.csv"`：UTF-8 CSV，可带 BOM，四列 appid,name,store_url,installed。appid 正整数且唯一，installed 只允许 true/false。导入视为用户指定账号的完整快照，请人工核对账号。
- 本机安装状态由 steamapps/libraryfolders.vdf 和各库 appmanifest_*.acf 估计，不根据安装推断所有权。--skip-installed 跳过扫描，沿用旧值、新款暂设 false。--offline 仅扫描本机，沿用上次所有权，包括上次未安装的条目，无法发现新购和退款。
- --dry-run 只预览；有移除先检查差异及过滤条件，确认后才加 --accept-removals。过滤明确试玩、好友通行证、系统组件和配置 non_game_appids。仅本地 manifest 单独报告。--no-proxy 临时直连。
- 结果为 step1/steam_library.csv 和 library_diff.txt。旧快照在账号数据根 backup/。不要在对话或日志中打印配置、浏览器页面或 API 请求详情。
