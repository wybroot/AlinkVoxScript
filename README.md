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
- 存储子系统设计（v1.0）：[docs/AlinkVoxScript-存储子系统设计-v1.0.md](docs/AlinkVoxScript-存储子系统设计-v1.0.md) —— MinIO、files 注册表、生命周期、容量规划
- 开发计划（v1.0）：[docs/AlinkVoxScript-开发计划-v1.0.md](docs/AlinkVoxScript-开发计划-v1.0.md) —— 里程碑任务拆分与估算
- 测试要求（v1.0）：[docs/AlinkVoxScript-测试要求-v1.0.md](docs/AlinkVoxScript-测试要求-v1.0.md) —— 分层测试、覆盖率门槛、用例清单、CI
- 冒烟与验收要求（v1.0）：[docs/AlinkVoxScript-冒烟与验收要求-v1.0.md](docs/AlinkVoxScript-冒烟与验收要求-v1.0.md) —— 冒烟清单、验收标准、演示脚本、发布门禁
- 开发约定（编码 agent 必读）：[CLAUDE.md](CLAUDE.md)
- [变更记录](CHANGELOG.md) · [交付验收与待办](docs/reports/release-readiness.md)

## 技术栈

- 后端：FastAPI + SQLAlchemy 2 + Celery + Redis + PostgreSQL
- 前端：Vue 3 + TypeScript + Vite + Naive UI
- 识别：faster-whisper / FunASR（本地）+ 云厂商适配器；说话人分离 pyannote；LLM 可插拔
- 存储：MinIO（S3 兼容）对象存储；开发环境可用本地目录驱动
- 部署：Docker Compose，GPU ≥ 8GB

## 状态

Sprint 0 脚手架与本地验收已完成，记录见 [Sprint 0 报告](docs/reports/sprint-0.md)。M1-11 存储底座已实现，见 [M1-11 自测报告](docs/reports/m1-11.md)：MinIO/local、files/file_references、两段式服务、配额、独立留存、转码与手动清理。M1-1 密码/管理员种子也已实现，见 [M1-1 自测报告](docs/reports/m1-1.md)。M1-2 JWT 登录/刷新/吊销、限流与强制改密已实现，见 [M1-2 自测报告](docs/reports/m1-2.md)。M1-3 用户列表/创建/修改/禁用/重置密码 API 已实现，见 [M1-3 自测报告](docs/reports/m1-3.md)。M1-4 两段式上传鉴权 API、媒体校验与配额已实现，见 [M1-4 自测报告](docs/reports/m1-4.md)。M1-5 归一化、Celery / Redis 任务框架和任务查询 / 取消已实现，见 [M1-5 自测报告](docs/reports/m1-5.md)。M1-6 ASR 适配层、mock 与离线 faster-whisper 已实现，见 [M1-6 自测报告](docs/reports/m1-6.md)。M1-7～10 的生产转写流水线、查询/权限播放、真实前端上传出稿/回放和统一审计已实现，见 [本轮验收](docs/reports/m1-final.md)。M2-1～3 也已实现会话状态机、采集 WS 与 Silero VAD/ring，验收见 [M2-1～3 报告](docs/reports/m2-3.md)。M2-4～6 已接入识别、回填和观众 WS，见 [验收报告](docs/reports/m2-6.md)。M2-7～10 已接通实时控制台、观众页和结束后归档回放，见 [验收报告](docs/reports/m2-10.md)。M2-11～12 已接入延迟测量和 LocalAgreement 原型，见 [策略对比](docs/reports/strategy-comparison.md)。M3-1～3 已接通版本、编辑冲突与成员面板，见 [协作验收](docs/reports/m3-3.md)。M3-4～6 已接通文件夹、标签与组合搜索，见 [组织与检索验收](docs/reports/m3-6.md)。M3-7～8 已接通四格式导出、版本面板与摘要占位，见 [导出与版本验收](docs/reports/m3-8.md)。M4-1～3 已接入说话人分离、改名改色和 LLM 适配器，见 [本轮验收](docs/reports/m4-3.md)。M4-4～6 已接通模板、摘要任务和引擎配置，见 [摘要与引擎验收](docs/reports/m4-6.md)。M4-7～9 已接通管理后台、系统设置和周期清理，见 [验收记录](docs/reports/m4-9.md) 与 [调度命令](backend/README.md)。M4-10～11 已接通实时会后分离和[本地采集 Agent](agent/README.md)，见[本轮验收](docs/reports/m4-11.md)。M4-12～15 已实现容器部署、独立 ASR 与结构化摘要，见[验收记录](docs/reports/m4-15.md)。中文 large-v3/GPU 性能仍待验收，GitHub Actions 远端结果以分支运行记录为准。

生产部署：准备离线模型后运行 `deploy/vox up`，默认 https://localhost:8443。配置、升级、备份与恢复见[运维手册](docs/operations.md)。

## 开发环境快速开始

仅开发环境使用下列默认凭据。需要 Docker Compose v2；本机开发使用 Python 3.11 与 Node 20.19+。

```bash
# 一键启动 PostgreSQL、Redis、MinIO、私有桶初始化、API 与前端
# 首次运行自动构建开发镜像
docker compose -f deploy/docker-compose.dev.yml up -d --build --wait
# 数据表迁移（显式执行，便于检查与回退）
docker compose -f deploy/docker-compose.dev.yml exec api alembic upgrade head
curl http://localhost:8000/healthz
```

打开 http://localhost:5180，未登录会跳到登录页。管理员先通过 [CLI 初始化账号](backend/README.md#m1-1-初始管理员)与[默认引擎](backend/README.md#文件转写m1-7)，准备离线模型后，登录、首登改密、上传即可出稿和点段回放。API 文档：http://localhost:8000/docs。

```bash
# 后端检查（容器 Python 3.11）
docker compose -f deploy/docker-compose.dev.yml exec api ruff check .
docker compose -f deploy/docker-compose.dev.yml exec api ruff format --check .
docker compose -f deploy/docker-compose.dev.yml exec api mypy app
docker compose -f deploy/docker-compose.dev.yml exec api pytest --cov=app --cov-fail-under=70
# 验证迁移与模型一致
docker compose -f deploy/docker-compose.dev.yml exec api alembic check
# 前端检查与构建（容器 Node 20）
docker compose -f deploy/docker-compose.dev.yml exec frontend npm run lint
docker compose -f deploy/docker-compose.dev.yml exec frontend npm run format:check
docker compose -f deploy/docker-compose.dev.yml exec frontend npm run typecheck
docker compose -f deploy/docker-compose.dev.yml exec frontend npm test
docker compose -f deploy/docker-compose.dev.yml exec frontend npm run build
```

数据库集成测试创建并清理 `sprint0_test_<uuid>` 独立数据库，需要开发数据库账号具有 CREATEDB 权限，不回退开发库。`alembic downgrade base` 是清空用户表的破坏性操作，仅在空测试库演练。

本机热更新：先启动 `postgres redis minio`，并用 `docker compose -f deploy/docker-compose.dev.yml run --rm minio-init` 初始化私有桶。后端进入 `backend/`，复制 `.env.example` 为 `.env`，用 Python 3.11 虚拟环境安装 `pip install -r requirements.lock`，运行 `uvicorn app.main:create_app --factory --reload --no-access-log --no-proxy-headers`。前端进入 `frontend/`，运行 `npm ci && npm run dev`（Vite 默认代理本机 8000 端口）。环境变量经 `backend/app/core/config.py` 加载。

开发前端默认监听 `0.0.0.0:5180`，仅在可信局域网中使用，其他设备打开 `http://<开发机局域网IP>:5180`。设 `FRONTEND_HOST=127.0.0.1` 可限制为仅本机。局域网 HTTP 页面无法直接使用浏览器麦克风，现场采集请使用可信 HTTPS。

其他默认端口：API 8000、PostgreSQL 55432、Redis 56379、MinIO S3 59000 / 控制台 59001；均绑定 localhost。可用 `API_PORT`、`FRONTEND_PORT`、`POSTGRES_PORT`、`REDIS_PORT`、`MINIO_PORT`、`MINIO_CONSOLE_PORT` 覆盖；更改本机数据库端口时同步 `.env`。停止用 `docker compose -f deploy/docker-compose.dev.yml down`，数据保留在命名卷中。

开发镜像包含检查工具，不是生产镜像。模型需按 backend/README.md 显式准备至独立只读卷；HTTPS 部署、推理环境要求与备份恢复见[运维手册](docs/operations.md)。

本地验收原始报告与截图放在 `.artifacts/`，不提交 Git；CI 报告从 GitHub Actions artifacts 下载。`docs/reports/` 保留验收摘要、分析文档和依赖许可清单。

存储手动管理与本机/容器 endpoint 配置见 [backend/README.md](backend/README.md)。MinIO 控制台 http://localhost:59001，仅开发凭据 `minio-dev` / `minio-dev-password`。
