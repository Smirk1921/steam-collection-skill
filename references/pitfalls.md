# 迁移和故障处理

- v1 → v2：保留旧目录备份。新建非敏感配置，填数字 ID 和原有 collection_id_salt；不要复制旧登录配置、浏览器目录或会话日志。用 fetch_library.py --import-csv 导入准确库存，再用 classify.py init --defs 指定旧 categories.json 数组。数组迁移仅导入编码/名称，须按实际情况补规则和工具映射。不要把示例类目直接套在旧盐上。
- 将已有已确认/待确认 CSV 按 [表格规范](categories-guide.md) 放入新 step2，确认列名、空值、来源和 A 策略。无待确认时 pending_confirmation.csv 也要保留表头；旧 a_extras.json 仅 live 模式迁移。validate 后再决定是否补复核。旧批次不可信作当前结果，重建 prepare。全量 run --replace 会覆盖人工分类。
- 若旧配置含有效登录凭据，请在 Steam 设备管理中核对会话、撤销旧授权。不要把旧目录加入 Git 或随技能分享。
- Steam 账号与路径不符：检查数字 ID、环境变量和配置，确认根目录下有对应 userdata 子目录。写入仅 Windows，非 Windows 可导入并分类。不要以提权或关闭检测代替路径确认。
- 出现锁文件：先确认没有脚本在运行，核对锁中 PID；有 .incomplete.json 时参照其中的 backup 和 before 恢复所有原文件并比对 SHA-256。before 值为 null 表示此前不存在，把这次新建的文件另行隔离。核对完成再移走中断标记和残留锁。写入 Steam 时的锁在目标文件旁；检查 step4/backup 回执和文件摘要。
- 缓存请求失败重跑 fetch-info。安装目录不可用时先检查库盘；网页结构变化可改导入完整 CSV，不能把 manifest 当作所有权。
- 同目录原子替换失败（EXDEV / WinError 17）：不要改用覆盖复制。若账号目录位于重定向或虚拟盘，可将 STEAM_COLLECTION_HOME 指向包外本地绝对路径。已有数据需先确认没有中断事务，完整迁移账号子目录，验证启动时打印的库存路径和 SHA-256，再运行 classify.py validate。若失败的是 Steam 目标目录，停止写入并检查该磁盘，切换账号目录不能解决目标盘问题。
