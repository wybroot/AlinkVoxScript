# AlinkVoxScript（声笺）· 开发约定

本文件面向在本仓库工作的编码 agent。设计已定稿，实现前必须按顺序阅读下列文档。

## 必读文档

1. `docs/AlinkVoxScript-系统设计-v1.0.md` — 需求、架构、决策依据
2. `docs/AlinkVoxScript-详细设计-v1.0.md` — **实现前必读 §17「复审补充约定」**：管线部署位置、并发上限、竞态、时钟、WS 鉴权与背压等硬约定
3. `docs/AlinkVoxScript-存储子系统设计-v1.0.md` — MinIO、files 注册表、生命周期与配额（M1 必读）
4. `docs/AlinkVoxScript-开发计划-v1.0.md` — 任务拆分、顺序、估时（按任务 ID 执行）
5. `docs/AlinkVoxScript-测试要求-v1.0.md` — 用例编号与覆盖率门槛
6. `docs/AlinkVoxScript-冒烟与验收要求-v1.0.md` — 交付验收标准

## 铁律

- **只按设计文档实现**。文档矛盾或缺漏时，停止并提交「设计变更建议」，不自行发挥。
- **提交署名只使用仓库所有者本人**，不添加 `Co-Authored-By` 或任何共同作者行。
- v1 明确不做：公开可见性、对外 REST API、自助注册、SRT/VTT 导出、视频硬字幕、原生客户端、字级时间戳。
- 不复制 AGPL 系项目（Scriberr/Whishper 等）的代码，只借鉴思路；引入新依赖前登记许可证核查。
- 非结构化数据（原件/播放音频/导出）必须经 `files` 注册表与 BlobStore 读写，禁止绕过直写磁盘路径。
- 接口字段、表结构、实时参数变更必须同 PR 更新 `docs/` 对应章节。
- 新增功能必须附单元或集成用例；关键模块（权限、实时管线、版本锁、留存）覆盖率 ≥ 85%，整体 ≥ 70%。

## 当前状态

- 设计 v1.0 已收口，Sprint 0 脚手架已实现，本地验收见 `docs/reports/sprint-0.md`。
- M1-11 存储底座已实现，自测见 `docs/reports/m1-11.md`；已确认引用模型变更见 `docs/reports/m1-11-design-change-proposal.md`。
- M1-1 用户/密码与管理员种子已实现，自测见 `docs/reports/m1-1.md`；管理员初始化命令见 `backend/README.md`。
- 下一步：**M1-2 JWT 签发/刷新/吊销、登录限流与首登改密**。M1-4 接上传 API，M1-8 接播放权限/302，M4-9 接周期调度与孤儿巡检。GitHub Actions 工作流已配置，远端结果以分支 GitHub Actions 为准。
- 任务顺序与依赖见开发计划 §3，PR 描述中引用对应任务 ID（如 M2-12）。

## 分工

- 设计/审计角色：维护设计文档、评审接口与代码、核对测试与验收证据。
- 编码 agent：按任务 ID 实现，附测试证据；里程碑验收前配合冒烟清单。

## 编码规范摘要

- 后端：`ruff format` + `ruff check` + `mypy`；async SQLAlchemy 2.0；统一 `AppError(code)`，未知异常返回 `INTERNAL_ERROR` 并记录 trace id；禁止裸 SQL 拼接。
- 前端：ESLint + Prettier；Vue3 `<script setup lang="ts">`；状态集中在 Pinia；WS 生命周期统一封装（`useLiveSocket`）；摘要 Markdown 渲染必须 DOMPurify 清洗。
- 提交：`<type>(<scope>): 摘要`（feat/fix/test/docs/refactor/chore）；里程碑打 tag `v0.1.0`(M1) / `v0.2.0`(M2) / `v0.3.0`(M3) / `v0.4.0`(M4)。
- 时间一律 UTC 存储；音频时间戳由服务端样本计数换算（见详细设计 §17.5）。

## 快速开始


仅开发环境使用下列默认凭据。需要 Docker Compose v2；本机开发使用 Python 3.11 与 Node 20.19+。

```bash
# 一键启动 PostgreSQL、Redis、MinIO、私有桶初始化、API 与前端
# 首次运行自动构建开发镜像
docker compose -f deploy/docker-compose.dev.yml up -d --build --wait
# 数据表迁移（显式执行，便于检查与回退）
docker compose -f deploy/docker-compose.dev.yml exec api alembic upgrade head
curl http://localhost:8000/healthz
```

打开 http://localhost:5173，未登录会跳到登录页。目前提供登录接入骨架与空工作台；管理员可通过 CLI 初始化（见 backend/README.md），真实 JWT 登录与改密服务由 M1-2 接通。API 文档：http://localhost:8000/docs。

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

本机热更新：先启动 `postgres redis minio`，并用 `docker compose -f deploy/docker-compose.dev.yml run --rm minio-init` 初始化私有桶。后端进入 `backend/`，复制 `.env.example` 为 `.env`，用 Python 3.11 虚拟环境安装 `pip install -r requirements.lock`，运行 `uvicorn app.main:create_app --factory --reload --no-access-log`。前端进入 `frontend/`，运行 `npm ci && npm run dev`（Vite 默认代理本机 8000 端口）。环境变量经 `backend/app/core/config.py` 加载。

默认端口：API 8000、前端 5173、PostgreSQL 55432、Redis 56379、MinIO S3 59000 / 控制台 59001；均绑定 localhost。可用 `API_PORT`、`FRONTEND_PORT`、`POSTGRES_PORT`、`REDIS_PORT`、`MINIO_PORT`、`MINIO_CONSOLE_PORT` 覆盖；更改本机数据库端口时同步 `.env`。停止用 `docker compose -f deploy/docker-compose.dev.yml down`，数据保留在命名卷中。

开发镜像包含检查工具，不是生产镜像。GPU、模型、Celery、TLS 与正式部署按后续里程碑实现。
