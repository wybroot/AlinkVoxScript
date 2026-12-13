<p align="center">
  <img src="frontend/public/favicon.svg" width="72" height="72" alt="声笺声波标识">
</p>
<h1 align="center">声笺 · AlinkVoxScript</h1>
<p align="center">面向团队的私有化语音转写工作台，支持现场字幕、录音转写与多人校对。</p>
<p align="center">
  <img src="docs/images/stack/python.svg" alt="Python 3.11">
  <img src="docs/images/stack/fastapi.svg" alt="FastAPI">
  <img src="docs/images/stack/typescript.svg" alt="TypeScript">
  <img src="docs/images/stack/vue.svg" alt="Vue 3">
  <img src="docs/images/stack/postgresql.svg" alt="PostgreSQL">
  <img src="docs/images/stack/docker.svg" alt="Docker Compose">
</p>
<p align="center">
  <a href="#开发环境快速开始">快速开始</a> ·
  <a href="#浏览器拾音">麦克风与 HTTPS</a> ·
  <a href="docs/operations.md">部署与运维</a> ·
  <a href="#技术栈与插件">技术栈与插件</a> ·
  <a href="#技术架构">技术架构</a> ·
  <a href="#文档">文档索引</a>
</p>

![声笺工作台：按文件夹和标签检索稿件，查看时长、字数及处理状态](docs/images/workbench.png)

<details>
<summary>查看登录页和移动端实时转写（演示数据）</summary>
<p>
  <img src="docs/images/login.png" width="73%" alt="声笺登录页">
  <img src="docs/images/live-mobile.png" width="21%" alt="手机端新建实时转写、选择输入设备与试音">
</p>
</details>

**声笺把一场会议变成可以回听、查找和共同校对的文字稿。** 可以从一段已有录音开始，也可以在会议现场采集音频，把字幕送到手机、平板和大屏。会议结束后，成员在同一份稿件上整理内容，不需要传递多个文档副本。

> **v0.0.1：可在隔离环境试用，尚未通过生产验收。** 已用真实 CPU 模型完成上传、出稿、回放和空库恢复。正式设备上的识别质量、实时延迟、并发及整套现场验收仍待完成。详见[交付核对](docs/reports/release-readiness.md)。

| 你想做什么 | 从这里开始 |
| --- | --- |
| 第一次安装，拿到第一份文字稿 | [快速开始](#开发环境快速开始)，准备一段有清晰人声的 WAV 或 MP3 |
| 已有账号，想主持、参会或校对 | [使用指南](#使用指南) · [浏览器拾音](#浏览器拾音) |
| 评估是否适合团队 | [需求分析](#需求分析) · [设计思路](#设计思路) · [技术架构](#技术架构) |
| 部署、排障或二次开发 | [生产部署](#生产部署) · [常见问题](#常见问题) · [开发与验证](#开发与验证) |

## 开发环境快速开始

这条路径使用 **Docker Compose + CPU + 多语言 tiny 模型**。不需要 GPU、外部大模型账号或麦克风。tiny 用来验证流程，不适合据此评价正式中文转写质量。

### 1. 准备环境并启动

本版按 Linux x86-64 验证。MinIO 使用[固定摘要的社区归档镜像](docs/dependency-licenses.md)，需要访问 ghcr.io。上游版本已停止维护，正式部署前应评估受维护的存储方案。

准备 Git、运行中的 Docker、支持 `--wait` 的 Compose v2、Bash、curl 和现代浏览器。第一次构建要能取得镜像和依赖；模型需另行准备。以下命令使用默认项目名、默认端口，在同一个终端执行。已在仓库根目录可跳过前两行。

```bash
git clone --branch v0.0.1 https://github.com/wybroot/AlinkVoxScript.git
cd AlinkVoxScript
docker compose version
export FRONTEND_HOST=127.0.0.1
dev() { docker compose -f deploy/docker-compose.dev.yml "$@"; }
dev up -d --build --wait
dev ps -a
curl -fsS http://localhost:8000/healthz
```

预期：`db-init`、`minio-init` 完成后退出且退出码为 0，API、Worker、前端等长期服务保持运行。健康响应中 `database` 和 `redis` 均为 `true`。**到这里可以登录，但还不能识别语音。** 新开终端要重新定义 `dev` 函数及绑定地址；也可以用 `docker compose -f deploy/docker-compose.dev.yml` 替换 `dev`。

### 2. 首次登录

```bash
# 只在可信终端读取，不要放进截图或工单
dev exec -T api cat /data/admin.password
```

打开 <http://localhost:5180>，用户名 **admin**，密码为上面显示的随机临时密码。按提示修改密码后进入工作台。开发编排会迁移数据库，仅在用户表为空时创建管理员。重启不会重置密码；改密后初始文件不再代表当前密码。普通成员由管理员创建账号，没有公开注册入口。

### 3. 准备识别模型

选择一种方式。服务不会自动下载权重，也不会在识别失败时改用模拟文本。

**联网准备**：下列命令只在一次性容器中把模型卷额外挂为可写，打印并使用同一个模型提交号。保留该提交号以便复现。运行中的 API 与 Worker 仍通过只读的 `/models` 访问。

```bash
dev run --rm -T --no-deps --user 0 \
  -v alinkvoxscript-dev_whisper_models:/write-models api python -c '
from huggingface_hub import HfApi, snapshot_download
repo = "Systran/faster-whisper-tiny"
revision = HfApi().model_info(repo).sha
print(repo, revision, flush=True)
snapshot_download(repo, revision=revision, local_dir="/write-models/tiny",
    allow_patterns=["model.bin", "config.json", "tokenizer.json",
                    "vocabulary.*", "preprocessor_config.json"])'
```

**离线准备**：在已能运行开发镜像的主机上，把已核验的 CTranslate2 模型文件放到一个目录。该目录的顶层应直接包含 `model.bin`、`config.json`、`tokenizer.json` 和 `vocabulary.txt` 或 `vocabulary.json`。将示例路径替换为实际绝对路径，只在空目标目录上执行。

```bash
dev run --rm -T --no-deps --user 0 \
  -v /absolute/path/to/tiny:/source:ro \
  -v alinkvoxscript-dev_whisper_models:/write-models api cp -r /source /write-models/tiny
```

### 4. 设置默认引擎并验证

```bash
dev exec -T api python -m app.services.engines --provider faster_whisper --model tiny
dev exec -T api python -m app.preflight
```

预期：返回引擎 ID，预检显示桶可访问、默认模型已加载。初始化命令**不会覆盖已有默认引擎**；若显示其他模型，在管理后台检查默认项。开发预检使用单独进程，首次实际转写仍可能有模型加载时间。

### 5. 验证第一份稿件

1. 在工作台点「上传文件」，选一段约一分钟、已授权使用的清晰录音。选择与录音一致的语言，先不要开启说话人分离或摘要。
2. 等待任务完成，打开稿件。应能看到带时间戳的段落，点击一段能从对应位置回放。
3. 改一个字并保存，刷新后确认修改仍在，查看版本历史，再导出 Markdown 检查内容。这样就验证了存储、队列、推理、编辑和下载。
4. 用完执行 `dev down`；下次 `dev up -d --wait`。普通停止保留命名卷。**不要加 `-v`**，否则会删除数据库、音频和模型卷。

## 使用指南

| 身份与目标 | 操作及结果 |
| --- | --- |
| 管理员：让同事加入 | 在后台建号并单独交付临时密码；成员首次登录改密。配置配额、上传上限和留存周期，再按需配置摘要引擎。 |
| 主持人：开一次会议 | 「实时转写」中选择语言、输入设备、归档位置和是否保存音频。先试音，再开始。复制观众链接或展示二维码。结束后等待归档，只有保存了音频且仍在留存期内才能回听。 |
| 观众：跟随字幕 | 登录后打开链接，可暂停跟随、回看、恢复跟随或投屏，不影响主持人录音。持链接的已登录用户可看直播，链接不要发到无关群组。 |
| 稿件所有者：分配校对 | 按成员授权只读或编辑。观看过字幕不等于拥有归档权限。用文件夹、标签、标题或正文检索，点命中段落核对录音。 |
| 校对者：整理并交付 | 调整文字、起止时间及说话人。发生冲突时先核对新版本。定稿后由有权限的人锁定；需要修改时先解锁。可导出 TXT、Markdown、DOCX 或 PDF。 |
| 会议整理：生成纪要 | 配置 LLM 和模板后手动或自动生成摘要，可提取待办、决定和人员。摘要对应生成时的稿件版本，校对后按需重新生成并人工核实。 |

## 浏览器拾音

**麦克风插在打开浏览器的那台设备上，不需要接到服务器。** 在本机用 http://localhost:5180/live/new 即可试音。其他机器访问局域网 IP 时需要浏览器信任的 HTTPS；仅开放 443 不能解决证书、权限或网络路由问题。

快速开始限制了本机访问。在已限制来源的测试网内，按下面步骤开放指定网卡。替换示例 IP 为开发机真实局域网 IPv4。需要 Bash、OpenSSL 和 Docker Compose。默认 HTTP 和 HTTPS 端口分别为 5180、5181，登录态按地址独立。

```bash
export FRONTEND_HOST=192.168.1.20
bash deploy/dev-https "$FRONTEND_HOST"
```

1. 在采集设备上取得 `deploy/state/dev-public/voxs-dev.crt`（也可从原 HTTP 地址的 `/lan/voxs-dev.crt` 下载），将文件 SHA-256 与开发机脚本输出核对。仅在确认一致后，按设备管理要求信任此开发 CA。Windows 可用 PowerShell 的 `Get-FileHash .\voxs-dev.crt` 核对，在当前用户的“受信任的根证书颁发机构”中导入。测试结束请移除。
2. 在插有 USB 麦克风的电脑上打开 `https://<开发机局域网IPv4>:5181/live/new`。确认证书无告警，登录后点“刷新设备”授权，再从“输入设备”选择具体麦克风，点击“麦克风试音”核对名称和电平。试音不创建会议，不上传音频。可直接开始转写或停止试音。会议中也可切换输入设备；设备断开时重新连接，刷新列表后选择设备或点“恢复拾音”。断开期间没有采集的声音无法补录。
   “回听试音”会先停止拾音，再播放最近最多 5 秒的本地声音。授权迟迟没有响应时可点“取消等待”；浏览器可能仍显示权限弹窗，稍后返回的音轨会被立即关闭。同一账号在当前标签页中会记住上次成功打开的麦克风，刷新页面不会自动开麦。设备 ID 变化后，仅在名称唯一匹配时恢复选择；未检测到或有同名设备时请重新选择并试音。
3. 仅用于可信开发网。签发私钥为一次性，服务端私钥只在 `deploy/state/dev-tls`，不可分发。IP 改变或证书到期时移走上述两个开发证书目录后重新签发、重新核对。生产环境使用正式可信证书。

USB 调音台也可作为系统音频输入。采集机不适合开浏览器时，见[本地采集 Agent](agent/README.md)；网络音频源由管理员配置。

<details>
<summary>受控测试网临时使用 443</summary>

**临时测试 443**：开发服务启动后，确认 443 未被其他项目占用，运行 `bash deploy/dev-https <测试入口IPv4> --test-443`。该入口独立于 5181，使用 `deploy/state/test-tls` 下单独的 IP 证书。测试电脑使用 `deploy/state/dev-public/voxs-test-443.crt`（也可从 HTTP 入口的 `/lan/voxs-test-443.crt` 下载），必须先核对文件 SHA-256 和脚本输出完全一致，按上面的步骤信任测试 CA，再打开 `https://<测试入口IPv4>/live/new`。测试结束后移除测试 CA，用 `docker compose -f deploy/docker-compose.dev.yml --profile test-https stop test-https` 关闭入口。

若已有可信证书，将证书链和私钥命名为 `server.crt` 和 `server.key`，放在独立的非公开目录，改用 `TEST_TLS_DIR=<绝对路径> docker compose -f deploy/docker-compose.dev.yml --profile test-https up -d --no-deps test-https`。监听端口不会自动配置公网路由。开发环境含固定密钥，远程测试应限制到测试来源或通过 VPN 接入，不要对全网开放。

</details>

## 需求分析

| 实际问题 | 产品设计 | 如何判断做到了 |
| --- | --- | --- |
| 长录音难找重点，文字又可能识别错 | 异步出稿、时间戳、正文检索、音文联动 | 搜到一句话后可以回到原声，校正人名和术语 |
| 现场要跟上发言，会后又要有完整记录 | 主持端采集，观众只读，先显示临时字幕，再确认和修正 | 观众回看不影响录制，停止后能在指定位置找到稿件 |
| 多人校对容易覆盖彼此修改 | 按稿授权、检查版本、保留快照、锁定定稿 | 只读成员不能改，冲突可定位，历史版本可恢复 |
| 会议内容敏感，音频占用大 | 私有部署、受限下载、审计、配额、原件与播放件独立留存 | 过期原件回收后仍有文字，播放件在其留存期内可用 |
| 团队只需要部分 AI 功能 | 识别、说话人分离和摘要分开配置 | 不装 LLM 也能转写、校对和导出 |

**边界**：定位是单机私有部署，不是公开注册的 SaaS。当前同时最多一个进行中或结束处理中的实时会话。设计目标包括采集端临时文本 3 秒内、平板确认文本 4 秒内、单会话至少 30 名观众、GPU 处理两小时音频不超过 30 分钟。这些是[目标](docs/AlinkVoxScript-系统设计-v1.0.md)，不是当前硬件实测承诺。

## 设计思路

- **文件和现场走两条路径。** 文件任务可以排队，Worker 负责耗时解码；现场用短窗口先给预览，按语音活动断句并回填。归档使用实时段落，不会默认把整场录音重新跑一遍文件识别。两种场景应分别测准确率。
- **实时观看和长期协作分开授权。** 采集令牌不放在观众链接里。归档后按所有者及明确授予的 `view`、`edit` 权限访问。版本快照保留修订依据，摘要记录源版本，便于识别过时结论。
- **文本与媒体分开管理。** PostgreSQL 存稿件和引用，MinIO 保存原件、播放件和导出文件。回收由保留策略和引用决定；直接删桶内对象会破坏回放或下载。
- **任务固定引擎配置。** 配置加密保存，任务和会话使用创建时的快照；切换默认项时既有任务不会随之改用新配置。模型权重另行管理，需要同时保留对应版本。

## 技术架构

### 技术栈与插件

| 用途 | 主要技术 |
| --- | --- |
| 语言与运行时 | ![Python 3.11](docs/images/stack/python.svg) ![TypeScript](docs/images/stack/typescript.svg) ![JavaScript](docs/images/stack/javascript.svg) ![Node.js](docs/images/stack/nodejs.svg) ![Bash](docs/images/stack/bash.svg) |
| 前端与插件 | ![Vue 3](docs/images/stack/vue.svg) ![Vite](docs/images/stack/vite.svg) ![Pinia](docs/images/stack/pinia.svg) ![Naive UI](docs/images/stack/naiveui.svg) ![Axios](docs/images/stack/axios.svg) ![Lucide](docs/images/stack/lucide.svg) |
| 后端与任务 | ![FastAPI](docs/images/stack/fastapi.svg) ![Pydantic](docs/images/stack/pydantic.svg) ![SQLAlchemy](docs/images/stack/sqlalchemy.svg) ![Celery](docs/images/stack/celery.svg) |
| 数据与存储 | ![PostgreSQL](docs/images/stack/postgresql.svg) ![Redis](docs/images/stack/redis.svg) ![MinIO](docs/images/stack/minio.svg) |
| 音视频与模型 | ![FFmpeg](docs/images/stack/ffmpeg.svg) ![Hugging Face](docs/images/stack/hugging-face.svg) ![PyTorch](docs/images/stack/pytorch.svg) ![Ollama](docs/images/stack/ollama.svg) |
| 部署与集成 | ![Docker Compose](docs/images/stack/docker.svg) ![Nginx](docs/images/stack/nginx.svg) ![GitHub Actions](docs/images/stack/github-actions.svg) |
| 检查与测试 | ![Ruff](docs/images/stack/ruff.svg) ![pytest](docs/images/stack/pytest.svg) ![ESLint](docs/images/stack/eslint.svg) ![Prettier](docs/images/stack/prettier.svg) ![Vitest](docs/images/stack/vitest.svg) ![Playwright](docs/images/stack/playwright.svg) |

语音识别使用 faster-whisper，实时场景也可选 FunASR。PyTorch 用于可选的说话人分离，Ollama 用于可选的本地摘要。详见[模型与数据边界](#模型与数据边界)。

### 服务拓扑

下图为单机生产拓扑。开发环境默认把 faster-whisper 放在 API 或 Worker 进程内，不依赖独立推理容器。

```mermaid
flowchart TD
    Client["浏览器：工作台 / 主持人 / 观众"] -->|HTTPS / WSS| Web["Nginx"]
    Agent["采集 Agent"] -->|WSS| Web
    Web -->|REST / WebSocket| API["FastAPI"]
    Web -->|签名请求| S3["MinIO 私有桶"]
    API --> DB["PostgreSQL"]
    API --> S3
    API <--> MQ["Redis 队列与实时事件"]
    Beat["Celery Beat"] --> MQ
    MQ --> Worker["Celery Worker + FFmpeg"]
    Worker --> DB
    Worker --> S3
    Worker --> ASR["独立 ASR 推理服务"]
    API --> ASR
    Worker --> LLM["可选 LLM"]
```

**文件路径**：客户端计算 SHA-256，申请上传并确认大小和摘要。创建稿件后 API 返回任务 ID；Worker 归一化音频、识别、按需分离说话人，保存段落和播放件。页面读取任务状态，回听时获取授权地址。

**实时路径**：浏览器 AudioWorklet 采集单声道 16 kHz PCM，按 20 ms 帧发送。API 处理采集与字幕分发，观众重连可补拉历史。结束后由后台任务归档，只有选择保存录音时才可在归档阶段分离说话人。

| 位置 | 技术与职责 |
| --- | --- |
| [frontend](frontend/README.md) | Vue 3、TypeScript、Pinia、Naive UI、Vite；录音、校对、投屏与后台 |
| [backend/app](backend/app) | Python 3.11、FastAPI、SQLAlchemy 2、Celery；接口、权限、实时会话和任务 |
| [backend/asr_service](backend/asr_service) | 内部推理服务，生产默认 CPU；不对浏览器开放 |
| [agent](agent/README.md) | 独立采集终端，向主持会话发送音频 |
| [deploy](deploy/README.md) | Compose、Nginx、证书、预检与备份入口 |
| [docs](docs) | 需求与设计基线、测试标准、阶段报告与运维手册 |

### 模型与数据边界

| 能力 | 当前实现 | 启用条件 |
| --- | --- | --- |
| 语音识别 ASR | faster-whisper 用于文件和实时，FunASR 用于实时；未交付通用云 ASR 适配器 | 准备相应模型与推理环境。`mock_asr` 仅用于模拟，不能用于质量验收 |
| 说话人分离 | pyannote，给段落分配说话人标签 | 使用 `WITH_PYANNOTE=1` 构建并准备单独的模型；不等于识别人员真实姓名 |
| 会议摘要 | OpenAI 兼容接口或 Ollama | 配置服务、模型及模板。使用外部接口会向该服务发送稿件内容，要求数据不出网时只配置批准的内网服务 |

## 生产部署

开发 Compose 使用固定测试密钥，默认前端绑定 `0.0.0.0`，快速开始已显式限制为本机。**不要用开发配置承接公网流量或真实会议资料。** 生产入口为 [deploy/vox](deploy/vox)，完整配置、证书替换、备份、空库恢复与回滚见[运维手册](docs/operations.md)。

| 步骤 | 放行条件 |
| --- | --- |
| 准备 | 独立持久盘、模型和可信域名证书；记录源码提交、镜像标签、模型版本。`VOX_STATE` 指向状态目录，`VOX_MODELS` 指向包含各模型子目录的根目录 |
| 初始化 | 按手册设置变量后运行 `deploy/vox up`。默认仅监听 `127.0.0.1:8443`；初始账号 admin，临时密码在 `$VOX_STATE/admin.password`。不要复制开发配置 |
| 验证 | 运行 `deploy/vox check`，从客户端实际完成登录、上传、转写、回放、直播和导出。预检不替代浏览器证书校验或业务验收 |
| 运维 | 监控磁盘、队列、失败任务和证书有效期。维护窗口使用 `deploy/vox backup` 停写备份；异地加密保存并在空库复验。状态目录不包含 PostgreSQL 命名卷 |
| 上线 | 在同一候选版本执行[现场冒烟](docs/AlinkVoxScript-冒烟与验收要求-v1.0.md)并处理[未关闭项](docs/reports/release-readiness.md) |

生产默认使用独立 CPU 推理服务、单进程 API、单并发 Worker 和一个 Beat。`VOX_GPU=1` 仅配置设备映射，还需要兼容的驱动、容器工具及 CUDA/cuDNN 运行库。不要直接增加 API 副本或推理并发。

## 常见问题

以下 `dev` 使用快速开始中的函数。先区分“网页能打开”“基础服务健康”“模型可加载”“已实际出稿”四种状态。

| 症状 | 优先检查 |
| --- | --- |
| 启动失败、首页打不开 | `dev ps -a` 和 `dev logs --tail 80 db-init minio-init api frontend`，检查端口冲突、镜像下载或初始化错误 |
| admin 初始密码不对 | 是否连接了旧卷或已改密？已有账号由其他管理员重置，不要删卷重装。非 Compose 初始化见[账号说明](backend/README.md#m1-1-初始管理员) |
| 服务正常但转写报 ENGINE_UNAVAILABLE | `dev exec -T api python -m app.preflight`；核对默认引擎、模型目录和读权限，检查 API 与 Worker 使用相同的密钥及模型卷 |
| 一直排队或页面很慢 | `dev logs --tail 100 worker api`，区分上传耗时、Worker 排队、推理冷启动和接口响应；检查队列、CPU、内存与磁盘余量 |
| 上传失败或播放报 403 | 检查用户配额、文件限制、磁盘水位、系统时钟和签名地址是否过期。生产反代须保留签名 Host，`PUBLIC_URL` 要与浏览器地址一致 |
| 找不到 USB 麦克风 | 先确认系统能录到声音，再核对浏览器所在设备、可信 HTTPS、系统和站点权限。授权后刷新列表，选中设备试音并回听 |
| 字幕不准或不同步 | 回听原声检查噪音、削波、语言选项；用同一音频对比文件与实时模式、不同模型。更换 GPU 本身不保证识别正确 |
| 停止后无法回放 | 确认是否选择留存、归档任务是否完成、播放件是否过期。文字存在不代表录音仍在 |
| 清理策略未执行 | 开发默认不启用 Beat，先按[存储说明](backend/README.md#m1-11-存储底座)执行只读检查，再决定是否启用定时维护 |

## 开发与验证

开发 API 文档：<http://localhost:8000/docs>。默认端口及覆盖变量如下，修改后重建相关服务。`backend/.env` 用于本机 Python 进程，Compose 容器配置见[开发编排](deploy/docker-compose.dev.yml)。

| 服务 | 默认端口 | 配置 |
| --- | --- | --- |
| 前端 HTTP / 可选 HTTPS | 5180 / 5181 | `FRONTEND_HOST`、`FRONTEND_PORT`、`FRONTEND_HTTPS_PORT` |
| API | 8000 | `API_PORT` |
| PostgreSQL / Redis | 55432 / 56379 | `POSTGRES_PORT`、`REDIS_PORT` |
| MinIO S3 / 控制台 | 59000 / 59001 | `MINIO_PORT`、`MINIO_CONSOLE_PORT` |

API、数据库、Redis 和 MinIO 开发端口只绑定本机。前端容器提供 Nginx 静态文件；改动后执行 `dev up -d --no-deps --build frontend`，或在开发机安装 Node.js 20.19+ 并执行 `npm --prefix frontend ci`、`npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173` 热更新。生产镜像不包含测试工具。

```bash
# 仓库根目录，使用专用开发测试环境，不连接生产数据库
dev exec -T api ruff check .
dev exec -T api ruff format --check .
dev exec -T api mypy app asr_service
dev exec -T api alembic check
dev exec -T api pytest -m "not gpu and not slow" --cov=app --cov-fail-under=70
npm --prefix frontend ci
npm --prefix frontend run lint
npm --prefix frontend run format:check
npm --prefix frontend test
npm --prefix frontend run build
```

前端构建包含类型检查。数据库集成测试会创建并清理独立测试库，需要 CREATEDB 权限；降级到 base 会删表，只能在可丢弃的测试库中演练。覆盖率分项门槛以 [CI](.github/workflows/ci.yml) 为准。原始截图、测试数据和报告存放在 `.artifacts/`，不入库。

## 文档

- [运维与恢复](docs/operations.md) · [功能核对与回归](docs/reports/product-gaps.md) · [依赖许可清单](docs/dependency-licenses.md)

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
