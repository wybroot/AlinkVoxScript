<p align="center">
  <img src="frontend/public/favicon.svg" width="72" height="72" alt="声笺声波标识">
</p>
<h1 align="center">声笺 · AlinkVoxScript</h1>
<p align="center">面向团队的私有化语音转写工作台，支持现场字幕、录音转写与多人校对。</p>
<p align="center">
  <a href="#开发环境快速开始">快速开始</a> ·
  <a href="#浏览器拾音">麦克风与 HTTPS</a> ·
  <a href="docs/operations.md">部署与运维</a> ·
  <a href="#文档">开发文档</a>
</p>

![声笺工作台：按文件夹和标签检索稿件，查看时长、字数及处理状态](docs/images/workbench.png)

<details>
<summary>查看登录页和移动端实时转写（演示数据）</summary>
<p>
  <img src="docs/images/login.png" width="73%" alt="声笺登录页">
  <img src="docs/images/live-mobile.png" width="21%" alt="手机端新建实时转写、选择输入设备与试音">
</p>
</details>

## 使用流程

| 场景 | 操作 |
| --- | --- |
| 已有音视频 | 在工作台选「上传文件」，设置语言与归档位置。任务完成后，点击段落可跳到对应录音。 |
| 现场会议 | 选「实时转写」，选择麦克风、试音并开始转写。已登录的观众可通过链接或二维码查看只读字幕，支持投屏。 |
| 查找与校对 | 按文件夹、标签、标题或正文检索，直接跳到命中段落。编辑时可逐段回听、调整时间和说话人、单段还原及定位冲突。回听需要仍有可用录音。 |
| 团队协作 | 按成员授予只读或编辑权限，保留版本历史，支持锁定、恢复及导出 TXT、Markdown、Word、PDF。 |
| 会议整理 | 配置 LLM 与模板，生成会议纪要、待办和关键词。管理员可管理用户、识别引擎、用量、审计和留存策略。 |

**项目状态：开发中，尚未正式发布。** CPU 可用于开发和流程验证。中文识别准确率、真实 GPU 延迟和并发能力仍待专项验收，不能用小模型的冒烟结果代替。见[功能核对与回归记录](docs/reports/product-gaps.md)和[交付验收清单](docs/reports/release-readiness.md)。

## 开发环境快速开始

需要 Docker Compose v2。以下命令从仓库根目录执行。开发配置含固定密钥，仅在可信网络使用。正式部署请按[运维手册](docs/operations.md)准备证书、密钥和模型。

```bash
# 一键启动 PostgreSQL、Redis、MinIO、私有桶初始化、API、Worker 与前端
# 首次运行自动构建开发镜像
docker compose -f deploy/docker-compose.dev.yml up -d --build --wait
# 查看首次登录的临时密码（仅在可信终端执行）
docker compose -f deploy/docker-compose.dev.yml exec -T api cat /data/admin.password
curl http://localhost:8000/healthz
```

### 首次登录

打开 http://localhost:5180，使用 **admin** 和上面命令显示的随机临时密码登录，首次登录必须修改密码。开发版 Compose 会自动执行迁移，仅用户表为空时创建管理员；重启不会重置账号。改密后请使用新密码，文件中的初始密码不再有效。禁止把密码提交到仓库。

非 Compose 部署见[手动初始化账号](backend/README.md#m1-1-初始管理员)。开发 API 文档：<http://localhost:8000/docs>。

### 配置识别引擎

服务启动成功不代表已经安装识别模型。首次转写前请先[准备离线模型](backend/README.md#m1-6-asr-适配层)，再[初始化默认引擎](backend/README.md#文件转写m1-7)。应用不会自动下载权重，也不会在识别失败时切换到模拟结果。

- **CPU 开发**：可用多语言 `tiny` 验证流程。模型目录名与默认引擎的 `--model` 参数应一致。
- **GPU 部署**：按目标模型准备推理环境。文件转写和实时字幕的解码策略不同，应分别验收。
- **其他采集方式**：浏览器直采之外，可使用[本地采集 Agent](agent/README.md)或管理员配置的网络音频源。

## 浏览器拾音

开发前端默认监听 `0.0.0.0:5180`，仅在可信局域网中使用，其他设备打开 `http://<开发机局域网IP>:5180`。设 `FRONTEND_HOST=127.0.0.1` 可限制为仅本机。局域网 HTTP 页面无法直接使用浏览器麦克风，现场采集请使用可信 HTTPS。

**局域网麦克风**：开发服务启动后，在开发机执行 `bash deploy/dev-https <开发机局域网IPv4>`，默认新增 HTTPS 端口 5181（环境变量 FRONTEND_HTTPS_PORT 可改）。需要 Bash、OpenSSL 和 Docker Compose。该开发入口与 HTTP 共用 API、存储和 WebSocket 代理，登录态按地址独立。

1. 在采集设备上取得 `deploy/state/dev-public/voxs-dev.crt`（也可从原 HTTP 地址的 `/lan/voxs-dev.crt` 下载），将文件 SHA-256 与开发机脚本输出核对。仅在确认一致后，按设备管理要求信任此开发 CA。Windows 可用 PowerShell 的 `Get-FileHash .\voxs-dev.crt` 核对，在当前用户的“受信任的根证书颁发机构”中导入。测试结束请移除。
2. 在插有 USB 麦克风的电脑上打开 `https://<开发机局域网IPv4>:5181/live/new`。确认证书无告警，登录后点“刷新设备”授权，再从“输入设备”选择具体麦克风，点击“麦克风试音”核对名称和电平。试音不创建会议，不上传音频。可直接开始转写或停止试音。会议中也可切换输入设备；设备断开时重新连接，刷新列表后选择设备或点“恢复拾音”。断开期间没有采集的声音无法补录。
   “回听试音”会先停止拾音，再播放最近最多 5 秒的本地声音。授权迟迟没有响应时可点“取消等待”；浏览器可能仍显示权限弹窗，稍后返回的音轨会被立即关闭。同一账号在当前标签页中会记住上次成功打开的麦克风，刷新页面不会自动开麦。设备 ID 变化后，仅在名称唯一匹配时恢复选择；未检测到或有同名设备时请重新选择并试音。
3. 仅用于可信开发网。签发私钥为一次性，服务端私钥只在 `deploy/state/dev-tls`，不可分发。IP 改变或证书到期时移走上述两个开发证书目录后重新签发、重新核对。生产环境使用正式可信证书。

**临时测试 443**：开发服务启动后，确认 443 未被其他项目占用，运行 `bash deploy/dev-https <测试入口IPv4> --test-443`。该入口独立于 5181，使用 `deploy/state/test-tls` 下单独的 IP 证书。测试电脑使用 `deploy/state/dev-public/voxs-test-443.crt`（也可从 HTTP 入口的 `/lan/voxs-test-443.crt` 下载），必须先核对文件 SHA-256 和脚本输出完全一致，按上面的步骤信任测试 CA，再打开 `https://<测试入口IPv4>/live/new`。测试结束后移除测试 CA，用 `docker compose -f deploy/docker-compose.dev.yml --profile test-https stop test-https` 关闭入口。

若已有可信证书，将证书链和私钥命名为 `server.crt` 和 `server.key`，放在独立的非公开目录，改用 `TEST_TLS_DIR=<绝对路径> docker compose -f deploy/docker-compose.dev.yml --profile test-https up -d --no-deps test-https`。监听端口不会自动配置公网路由。开发环境含固定密钥，远程测试应限制到测试来源或通过 VPN 接入，不要对全网开放。

## 开发与验证

开发 Compose 的 HTTP 和 HTTPS 入口共用 Nginx 提供的前端构建产物。前端修改后执行 `docker compose -f deploy/docker-compose.dev.yml up -d --no-deps --build frontend`；需要本地热更新时在 frontend 目录运行 `npm run dev`，注意避开已占用端口。HTTPS 代理配置变更后执行 `docker compose -f deploy/docker-compose.dev.yml --profile lan exec lan-https nginx -s reload`。

本机热更新：先启动 `postgres redis minio`，并用 `docker compose -f deploy/docker-compose.dev.yml run --rm minio-init` 初始化私有桶。后端进入 `backend/`，复制 `.env.example` 为 `.env`，用 Python 3.11 虚拟环境安装 `pip install -r requirements.lock`，运行 `uvicorn app.main:create_app --factory --reload --no-access-log --no-proxy-headers`。前端进入 `frontend/`，运行 `npm ci && npm run dev`（Vite 默认代理本机 8000 端口）。环境变量经 `backend/app/core/config.py` 加载。

```bash
# 后端检查（容器 Python 3.11）
docker compose -f deploy/docker-compose.dev.yml exec api ruff check .
docker compose -f deploy/docker-compose.dev.yml exec api ruff format --check .
docker compose -f deploy/docker-compose.dev.yml exec api mypy app
docker compose -f deploy/docker-compose.dev.yml exec api pytest --cov=app --cov-fail-under=70
# 验证迁移与模型一致
docker compose -f deploy/docker-compose.dev.yml exec api alembic check
# 前端检查：在安装了 Node.js 20.19+ 的开发机上运行，运行中的前端容器只含 Nginx
cd frontend
npm ci
npm run lint
npm run format:check
npm run typecheck
npm test
npm run build
```

数据库集成测试创建并清理 `sprint0_test_<uuid>` 独立数据库，需要开发数据库账号具有 CREATEDB 权限，不回退开发库。`alembic downgrade base` 是清空用户表的破坏性操作，仅在空测试库演练。

其他默认端口：API 8000、PostgreSQL 55432、Redis 56379、MinIO S3 59000 / 控制台 59001；均绑定 localhost。可用 `API_PORT`、`FRONTEND_PORT`、`POSTGRES_PORT`、`REDIS_PORT`、`MINIO_PORT`、`MINIO_CONSOLE_PORT` 覆盖；更改本机数据库端口时同步 `.env`。停止用 `docker compose -f deploy/docker-compose.dev.yml down`，数据保留在命名卷中。

本地验收原始报告与截图放在 `.artifacts/`，不提交 Git；CI 报告从 GitHub Actions artifacts 下载。`docs/reports/` 保留验收摘要、分析文档和依赖许可清单。

存储手动管理与本机/容器 endpoint 配置见 [backend/README.md](backend/README.md)。MinIO 控制台 http://localhost:59001，仅开发凭据 `minio-dev` / `minio-dev-password`。

## 技术栈

- 后端：FastAPI + SQLAlchemy 2 + Celery + Redis + PostgreSQL
- 前端：Vue 3 + TypeScript + Vite + Naive UI
- 识别：faster-whisper / FunASR（本地）+ 云厂商适配器；说话人分离 pyannote；LLM 可插拔
- 存储：MinIO（S3 兼容）对象存储；开发环境可用本地目录驱动
- 部署：Docker Compose，开发环境默认使用 CPU

## 文档

- 系统设计（v1.0，定稿）：[docs/AlinkVoxScript-系统设计-v1.0.md](docs/AlinkVoxScript-系统设计-v1.0.md)
- 详细设计（v1.0）：[docs/AlinkVoxScript-详细设计-v1.0.md](docs/AlinkVoxScript-详细设计-v1.0.md) —— DDL、接口契约、WS 协议、算法参数、权限矩阵
- 存储子系统设计（v1.0）：[docs/AlinkVoxScript-存储子系统设计-v1.0.md](docs/AlinkVoxScript-存储子系统设计-v1.0.md) —— MinIO、files 注册表、生命周期、容量规划
- 开发计划（v1.0）：[docs/AlinkVoxScript-开发计划-v1.0.md](docs/AlinkVoxScript-开发计划-v1.0.md) —— 里程碑任务拆分与估算
- 测试要求（v1.0）：[docs/AlinkVoxScript-测试要求-v1.0.md](docs/AlinkVoxScript-测试要求-v1.0.md) —— 分层测试、覆盖率门槛、用例清单、CI
- 冒烟与验收要求（v1.0）：[docs/AlinkVoxScript-冒烟与验收要求-v1.0.md](docs/AlinkVoxScript-冒烟与验收要求-v1.0.md) —— 冒烟清单、验收标准、演示脚本、发布门禁
- 开发约定（编码 agent 必读）：[CLAUDE.md](CLAUDE.md)
- [变更记录](CHANGELOG.md) · [交付验收与待办](docs/reports/release-readiness.md)

### 阶段验收

| 阶段 | 验收记录 |
| --- | --- |
| Sprint 0 | [项目骨架](docs/reports/sprint-0.md) |
| M1 | [存储](docs/reports/m1-11.md) · [账号](docs/reports/m1-1.md) · [鉴权](docs/reports/m1-2.md) · [用户管理](docs/reports/m1-3.md) · [上传](docs/reports/m1-4.md) · [任务](docs/reports/m1-5.md) · [识别](docs/reports/m1-6.md) · [文件转写](docs/reports/m1-final.md) |
| M2 | [实时采集](docs/reports/m2-3.md) · [识别与回填](docs/reports/m2-6.md) · [字幕分发与归档](docs/reports/m2-10.md) · [策略对比](docs/reports/strategy-comparison.md) |
| M3 | [协作](docs/reports/m3-3.md) · [组织与检索](docs/reports/m3-6.md) · [导出与版本](docs/reports/m3-8.md) |
| M4 | [说话人与 LLM](docs/reports/m4-3.md) · [摘要与引擎](docs/reports/m4-6.md) · [管理后台](docs/reports/m4-9.md) · [采集 Agent](docs/reports/m4-11.md) · [容器部署](docs/reports/m4-15.md) |
