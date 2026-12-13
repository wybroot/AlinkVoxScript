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
- M1-2 会话鉴权已实现，自测见 `docs/reports/m1-2.md`；鉴权业务端点复用 `app.api.auth.CurrentUser`。
- M1-3 用户管理 API 已实现，自测见 `docs/reports/m1-3.md`；管理端点复用 `app.api.admin_users.Admin`。
- M1-4 上传鉴权 API 与媒体校验已实现，自测见 `docs/reports/m1-4.md`。
- M1-5 归一化与 Celery / Redis 任务框架已实现，自测见 `docs/reports/m1-5.md`；任务处理器通过 `register_job_task` 注册。
- M1-6 ASR 协议 / 结果、显式 mock、离线 faster-whisper 适配器已实现，真模型 CPU 自测见 `docs/reports/m1-6.md`；内部引擎通过 `registry.build_engine` 构造，模型准备见 `backend/README.md`。
- M1-7～10 已实现生产转写流水线、查询/权限播放、前端上传出稿/回放及统一审计，验收见 `docs/reports/m1-7.md`～`m1-10.md` 和 `m1-final.md`。
- M2-1～3 已实现会话状态机、采集 WS、PCM/VAD 与 ring；验收见 `docs/reports/m2-1.md`～`m2-3.md`，补充约定见 `m2-capture-design-clarifications.md`。网关必须单进程；stop 的实际收尾/归档在 M2-7 接通。
- M2-4～6 已接入实时识别、确认段落入库、两段回填和 Redis 观众 WS；验收见 `docs/reports/m2-6.md`。
- M2-7～10 已实现收尾归档、实时控制台、观众页及加入审计；浏览器验收见 `docs/reports/m2-10.md`，移动端真机矩阵待补。
- M2-11～12 已实现会话计时、LocalAgreement 和策略对比，迁移 0008 默认 fixed_window，实测与待验项见 `docs/reports/strategy-comparison.md`。
- M3-1～3 已实现快照、锁定、批量编辑及成员管理；迁移 0009，验收见 `docs/reports/m3-3.md`。
- M3-4～6 已接通多层目录、个人标签与组合搜索，迁移 0010；验收见 `docs/reports/m3-6.md`。
- M3-7～8 已交付四格式导出、版本面板与摘要占位，迁移 0011；验收见 `docs/reports/m3-8.md`。
- M4-1～3 已接入文件说话人分离、编辑与 LLM 适配器。真实双人样本待验，见 `docs/reports/m4-3.md`。
- M4-4～6 已交付摘要模板、任务及引擎配置后台，迁移 0012。验收见 `docs/reports/m4-6.md`。
- M4-7～9 已接通后台用户、用量、审计、存储、设置和生命周期调度。开发环境的 Beat 通过 maintenance profile 启用，先执行只读演练，见 `docs/reports/m4-9.md`。
- M4-10～11 已接通实时会后分离与本地采集 Agent，SM-26 补验通过。真实模型和调音台待现场验证，见 `docs/reports/m4-11.md`。
- M4-12～15 已实现 HTTPS 部署、备份恢复、独立推理与结构化摘要，迁移 0013。见 `docs/operations.md` 和 `docs/reports/m4-15.md`。下一步核对 M4 里程碑验收缺项；中文 large-v3、GPU 性能、真实双人样本与调音台仍待对应环境，M5 属可选范围。
- M5-1～5 已接入网络流、FunASR 实时窗口、大屏、粤语及热词，完成在线说话人聚类预研。RTSP 长测和投屏浏览器自测通过，真实模型对比 A5-2 待验；见 `docs/reports/m5.md`。
- 任务顺序与依赖见开发计划 §3，PR 描述中引用对应任务 ID（如 M2-12）。
- 交付核对：0013 重启与独立恢复、CI 覆盖率和待验项见 `docs/reports/release-readiness.md`。尚未正式发布。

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
# 一键启动 PostgreSQL、Redis、MinIO、私有桶初始化、API、worker 与前端
# 首次运行自动构建开发镜像
docker compose -f deploy/docker-compose.dev.yml up -d --build --wait
# db-init 自动迁移，用户表为空时创建 admin。仅在可信终端查看初始密码。
docker compose -f deploy/docker-compose.dev.yml exec -T api cat /data/admin.password
curl http://localhost:8000/healthz
```

打开 http://localhost:5180，使用 admin 首登改密。重复启动不覆盖已有账号。准备离线模型并初始化默认识别引擎（见 backend/README.md）；没有有效默认引擎会返回 503。API 文档：http://localhost:8000/docs。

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

开发镜像包含检查工具，不是生产镜像。模型需显式准备至独立只读卷；生产部署及 GPU 前置条件见 `docs/operations.md`。
