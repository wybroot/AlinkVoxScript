# AlinkVoxScript 声笺

AlinkVoxScript（声笺）—— 智能语音识别与转写系统。面向团队内部使用、本地私有部署的真实产品原型。

## 核心能力

- **文件转写**：上传音频/视频，异步识别，带时间戳与（可选）说话人分离，支持回放联动与在线校对
- **实时转写**：现场拾音伪流式出字，同一会话实时分发到多台已登录平板（只读字幕，互不影响采集）
- **协作与产出**：多层文件夹与标签、最小编辑 + 版本锁定、成员分享、TXT/Markdown/Word/PDF 导出
- **AI 整理**：可插拔 LLM，会议纪要 / 待办 / 关键词摘要，触发方式后台可配
- **管理后台**：用户、ASR/LLM 引擎配置（本地与云 API 混合）、用量统计、审计日志、留存策略

## 文档

- 系统设计（v1.0，定稿）：[docs/AlinkVoxScript-系统设计-v1.0.md](docs/AlinkVoxScript-系统设计-v1.0.md)
- 详细设计（v1.0）：[docs/AlinkVoxScript-详细设计-v1.0.md](docs/AlinkVoxScript-详细设计-v1.0.md) —— DDL、接口契约、WS 协议、算法参数、权限矩阵
- 开发计划（v1.0）：[docs/AlinkVoxScript-开发计划-v1.0.md](docs/AlinkVoxScript-开发计划-v1.0.md) —— 里程碑任务拆分与估算
- 测试要求（v1.0）：[docs/AlinkVoxScript-测试要求-v1.0.md](docs/AlinkVoxScript-测试要求-v1.0.md) —— 分层测试、覆盖率门槛、用例清单、CI
- 冒烟与验收要求（v1.0）：[docs/AlinkVoxScript-冒烟与验收要求-v1.0.md](docs/AlinkVoxScript-冒烟与验收要求-v1.0.md) —— 冒烟清单、验收标准、演示脚本、发布门禁
- 开发约定（编码 agent 必读）：[CLAUDE.md](CLAUDE.md)

## 技术栈

- 后端：FastAPI + SQLAlchemy 2 + Celery + Redis + PostgreSQL
- 前端：Vue 3 + TypeScript + Vite + Naive UI
- 识别：faster-whisper / FunASR（本地）+ 云厂商适配器；说话人分离 pyannote；LLM 可插拔
- 部署：Docker Compose，GPU ≥ 8GB

## 状态

设计定稿，开发按里程碑 M1–M5 推进（见设计文档第 9 章）。
