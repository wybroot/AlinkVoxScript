# M1-7 必需补充：可重投的引擎快照

流水线需要遵守详细设计 §17.7 的引擎配置快照约定。既有 jobs DDL 只有 engine_id 的间接关联，无法在配置修改/删除或 worker 重启后恢复创建时的配置。

本次连续实施 M1-7～10，增加 jobs.engine_snapshot_encrypted（nullable text，历史/非转写任务可空）；使用部署的 FERNET_KEY 加密 `{engine_id, provider, config}`。创建时读取默认启用引擎并固定配置，提交后才发布 job UUID；消息中不携带配置或凭据。迁移 0005 可回退。引擎配置管理 UI 仍归 M4，当前提供幂等 seed CLI。

任务完成事务同时提交段落、播放音频注册、用量和 done 状态；成功后的消息重投只读取终态，不重复计费。未启动的已提交任务由 API 每 10 秒尝试补发，重复投递由 PostgreSQL advisory lock 及终态保护处理；已启动任务的退避重试不被补发绕过。
