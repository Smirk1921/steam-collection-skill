# 增量：保留已确认结果

先刷新并确认库存。无需先同步 A，apply 会按策略校准。总表和待确认表是基准，新增、上轮待确认及指定 appid 取并集，安装/改名/移除单独追踪。

```powershell
python scripts/incremental.py detect
# 可在 detect 后追加用空格分隔的 appid
python scripts/incremental.py fetch-info
python scripts/incremental.py prepare --size 25
# 完成 step5 本轮复核
python scripts/incremental.py merge
# 检查 step5/change_report.txt 和 diff_report.txt，用户确认
python scripts/incremental.py apply --dry-run
python scripts/incremental.py apply
python scripts/classify.py validate
```

- fetch-info 刷新目标元数据并预测。只用缓存时改成 classify；也可直接 prepare 后人工复核。没有新增也可用空批次完成同步。输入变更须重新 detect。
- [复核协议](methods-review.md) 不变，目录换成 step5。少量也写同格式 JSON。仅接受规则结果而不复核时，获用户同意后 merge 和 apply 都加 --allow-partial。已有未完成项不会强行标为确定。
- live 模式按当前命名空间中托管的 A 收藏集同步，含移出和表外成员。新增已安装默认按 new_installed；未安装不自动添加。工具无 A。查不到托管 A 就停止，不猜。必要时用户确认后用 apply --no-live-a 沿用表或 --a-from 指定备份。--clear-a-on-uninstall 明确清未安装款的 A。
- 仅校准 A 可运行 `python scripts/incremental.py sync-a --dry-run`，确认后去掉 --dry-run；可用 --from 指定快照。应在库存与总表同步时执行，变动会使已准备的复核失效。strict 不读取 live。
- 默认保留已移除条目。要剔除请在 apply 预览与正式命令都加 --prune；否则有保留行时 validate 和 build_collections.py 都须加 --keep-removed。表外手动 A 不等于所有权。
- 最后重新构建、出计划、单独确认写入，见 [写入协议](write-guide.md)。
