# 写入与恢复（仅 Windows）

1. 用户确认分类后运行 `python scripts/build_collections.py`。step4 内保存生成内容、类目定义和输入指纹。默认集合 ID 由版本化命名空间、账号及编码确定；旧版迁移须指定原有 collection_id_salt 才复用旧 ID。
2. `python scripts/write_steam.py --dry-run` 只预览；`python scripts/write_steam.py plan` 保存 step4/plans/<SHA256>.json。目标为 Steam 根下 userdata/<SteamID32>/config/cloudstorage/cloud-storage-namespace-1.json。检查实际账号、路径、成员增删、表外成员、保留的已移除项和双备份位置。确认用户接受所有差异，不要求用户在聊天中粘贴原始文件。
3. 默认只更新当前定义对应的确定性 ID；空集合会移除该托管条目，规则中已删除的编码不再托管。其他手工/动态集合、favorite、hidden、未知键和删除记录保留。命中动态或已删除 ID 的冲突须先人工解决。若原 ID 已删除且出现唯一同全名的静态 uc- 替代项，sync-a 可读取该项；写入默认拒绝。核实替代关系后可用 plan --adopt-replacements 明确接管，保留原删除记录和替代 ID。向用户展示接管清单，读取计划 changes[].add/remove 并按库存关联名称后再确认。live A 冲突先做 sync-a；有意重置 A 须额外授权后用 plan --replace-a 出新计划。
4. **用户明确同意该计划后**，请用户完全退出 Steam，再执行 `python scripts/write_steam.py apply --confirm <完整摘要>`。不要自动衔接。进程/注册表显示正在运行或进程检测不全就停止。摘要固定计划内容，不验证用户身份。输入、构建或目标变化后必须重新审阅。
5. 写入使用唯一 ID，step4/backup/<ID>/ 和 Steam 原文件旁各有原始备份，保留回执和计划。临时文件同步落盘，再原子替换并回读。若文件被其他进程改动，不强行覆盖。成功后请用户重新启动客户端核对，不承诺云同步结果。
6. 恢复：`python scripts/write_steam.py restore <备份ID>` 只生成恢复计划。先核对账号、备份及其他设置的变化。明确告知恢复会覆盖**整个**命名空间，包括备份之后的非收藏集修改。另行等待确认、退出 Steam，再用新的计划摘要执行 apply。恢复也会产生新备份。
