# backend

FastAPI 后端。启动、迁移与检查命令见根目录 README。业务功能按 M1–M4 实现。

详见[根目录快速开始](../README.md#开发环境快速开始)与[交付核对](../docs/reports/release-readiness.md)。

## M1-11 存储底座

实现与验收范围见 [M1-11 自测报告](../docs/reports/m1-11.md)。业务写入使用 `StorageService`，调用方管理数据库事务；不得绕过注册表直写原件、播放或导出路径。`build_playback` 下载受管原件、转码，再登记并上传播放对象。识别 WAV 通过 `normalized` 上下文管理，成功即删，异常保留 24h；`cleanup_scratch` 仅清理带失败标记的过期目录。

```bash
# 开发库迁移至 0002，建立文件、引用及外键所需基础表
docker compose -f deploy/docker-compose.dev.yml exec api alembic upgrade head
# 按类型 / 用户统计、磁盘水位（无后台页面时的管理入口）
docker compose -f deploy/docker-compose.dev.yml exec api python -m app.services.storage.cli stats
# 先演练到期引用、失败 WAV；只读巡检孤儿对象
docker compose -f deploy/docker-compose.dev.yml exec api python -m app.services.storage.cli cleanup --dry-run
docker compose -f deploy/docker-compose.dev.yml exec api python -m app.services.storage.cli orphans
# 实际执行清理（含 staging）
docker compose -f deploy/docker-compose.dev.yml exec api python -m app.services.storage.cli cleanup
# 启用唯一的 Beat 实例：每小时整点清理，UTC 03:30 巡检
docker compose -f deploy/docker-compose.dev.yml --profile maintenance up -d --build beat
```

以上命令从仓库根目录运行。清理会实际删除已无引用的对象，重复执行不重复释放引用。后台调整留存会从引用创建时间重算未释放引用的到期时间。原件与回放独立；实时录音使用回放策略。孤儿只告警。开发环境默认不开启 Beat。

Compose 内 `S3_ENDPOINT=http://minio:9000`；`S3_PUBLIC_ENDPOINT=http://localhost:59000` 用于签名。Vite 在前端同源代理 `/voxnote/` 签名链接，转发时保留签名 Host，局域网设备不必直连 MinIO。本机开发两者均设 `http://localhost:59000`。CORS 开发 Origin 为 `http://localhost:5180`。`STORAGE_CAPACITY_DIR` 必须探测 MinIO 所在数据盘（Compose 已只读挂载），不能指向 API 容器系统盘。

`STORAGE_BACKEND=local` 使用 STORAGE_DIR 同构目录与签名 URL，默认驱动为 s3。本机开发还需将 ffmpeg/ffprobe 安装到 PATH。后端测试会同时验证 local/S3，需启动 MinIO；每条 S3 用例创建独立测试桶并清理，不操作开发桶。上传业务 API 已由 M1-4 接入鉴权，调用流程见下文。


## M1-1 初始管理员

开发版 Compose 启动时由 db-init 自动升级数据库；仅在用户表为空时创建 `admin` 并随机生成初始密码。用以下命令查看，首次登录必须改密。已有用户时不会创建或重置账号；改密后该文件不代表当前密码。

```bash
docker compose -f deploy/docker-compose.dev.yml exec -T api cat /data/admin.password
```

如需手动创建其他管理员，先执行数据库迁移，再从仓库根目录运行以下命令（保留交互终端，默认不回显密码）：

```bash
docker compose -f deploy/docker-compose.dev.yml exec api python -m app.cli seed-admin --username admin --display-name 管理员
```

非交互部署使用 `--password-stdin`，通过受控管道向以下命令提供一行密码，不把密码写入命令参数、仓库或配置文件：

```bash
docker compose -f deploy/docker-compose.dev.yml exec -T api python -m app.cli seed-admin --username admin --display-name 管理员 --password-stdin
```

本机开发在 backend 目录执行 `python -m app.cli seed-admin ...`，使用 .env 中的数据库配置。新密码至少 8 个字符，UTF-8 编码不超过 72 字节；前后空格按密码原样保留，不接受 NUL。

成功输出 JSON（user_id、username、created），不输出密码或哈希。首次创建管理员会设置首登改密标志。重复运行保持原账号和密码，created=false；同名普通用户/禁用管理员报冲突，不会自动提升权限或恢复账号。失败退出码 1，输入取消退出码 130。

此命令完成用户与凭据初始化；JWT 登录、刷新、限流和首登改密 API 已由 M1-2 接通。验收见 [M1-1 自测报告](../docs/reports/m1-1.md)。


## M1-2 会话鉴权

先执行 `alembic upgrade head`，当前最新迁移 0006，0003 建立 refresh_tokens。管理员由上述 CLI 初始化，再通过 `/docs` 或 HTTP 客户端调用以下接口；前端首登改密页面已于 M1-9 接通。

| 接口 | 请求 | 结果 |
|---|---|---|
| POST /api/auth/login | username、password | access_token、refresh_token、user |
| POST /api/auth/refresh | refresh_token | 轮换后的双 token 与 user |
| POST /api/auth/change-password | Bearer + old_password、new_password | 204，解除首登限制，吊销其他会话 |
| GET /api/auth/me | Bearer | 当前用户（未改密返回 403） |
| POST /api/auth/logout | Bearer + 对应 refresh_token | 204，当前双 token 立即失效 |

access 默认 15 分钟、refresh 7 天；刷新后必须同时替换两个 token。旧 refresh 重用会吊销该用户全部会话，包括刚轮换出的会话。同用户名与实际连接 IP 在 5 分钟内错误密码 5 次后，第 6 次返回 429；成功登录清零。客户端 X-Forwarded-For 不参与限流分组。

业务路由使用 `user: CurrentUser`（从 `app.api.auth` 导入），统一执行签名、会话有效性、实时用户状态和强制改密检查；不得只解码 JWT 后直接使用其中的用户 ID。验收见 [M1-2 自测报告](../docs/reports/m1-2.md)。


## M1-3 管理员用户管理

使用已完成首登改密的管理员 Bearer 调用；可在 `/docs` 调试。普通用户无权调用，管理员不能禁用或降级自己。

| 接口 | 请求 | 结果 |
|---|---|---|
| GET /api/admin/users | q、status、page、page_size | 用户白名单字段与通用分页封套 |
| POST /api/admin/users | username、display_name、role、initial_password（可选） | 201，用户字段与仅返回一次的 initial_password |
| PATCH /api/admin/users/{id} | display_name、role、status 中至少一个非 null 字段 | 更新后的用户字段 |
| POST /api/admin/users/{id}/reset-password | 无请求体 | 200，initial_password |

创建与重置后，用户都必须先改密。未指定初始密码时自动生成；临时密码请在本次响应中保存并交给账号使用者，列表不会再次返回。重复用户名返回 409，不覆盖已有账号。列表默认每页 20 项、最多 100 项，q 按用户名/显示名字面子串匹配，支持 status=active|disabled。

禁用、角色变更及重置密码立即吊销该用户所有会话；重新启用需要重新登录。重置密码不会启用被禁用账号；重置自己的密码同样需要重新登录并改密。管理响应禁止缓存；操作记录管理员与目标用户的审计，失败不会留下部分修改。验收见 [M1-3 自测报告](../docs/reports/m1-3.md)。


## M1-4 两段式上传

使用已完成首登改密的账号 Bearer 调用；可在 `/docs` 调试元数据请求。

1. POST `/api/uploads/init`，JSON 为 `{filename, size_bytes, sha256, content_type}`。SHA-256 使用文件字节的小写十六进制值。
2. 按响应 method、url、headers 上传原始文件字节。默认 direct 模式返回 MinIO（或 local）的签名 PUT，默认有效 15 分钟；proxy 模式返回 `/api/uploads/{upload_id}/content`，需要同一账号 Bearer，成功 204。
3. POST `/api/uploads/{upload_id}/complete`，成功返回 `{file_id}`。失败可修正上传后重试；成功重试返回原 file_id，不新增引用或延长留存。

扩展名白名单为 mp3/wav/m4a/aac/flac/ogg/mp4/mov/mkv/avi；complete 会对大小 / 哈希校验通过的同一快照执行 ffprobe，文本伪装和无音轨视频返回 415。`max_upload_mb` 默认 2048MiB，`storage_quota_gb` 默认 10GiB；超限 / 配额不足返回 413。`file_max_hours` 默认 null，配置后超时长同样返回 413。策略来自 system_settings，管理设置接口按后续任务实现。

代理端点按实际字节限制声明大小，不依赖 Content-Length；少传或哈希不符在 complete 返回 409。匿名、未改密、禁用账号不能操作业务上传；他人的 upload_id 与不存在的 ID 均返回 404。底层签名 PUT 只写 incoming，成功 complete 后重放该 URL 不能修改已验证的 original。

此阶段只交付原件上传与 file_id；转写任务和播放接口按 M1-5~8 实现。验收见 [M1-4 自测报告](../docs/reports/m1-4.md)。


## M1-5 归一化与任务框架

先执行 `alembic upgrade head`（最新 0004），Compose 已包含独立 worker，使用相同数据库、Redis 与存储卷；开发并发 1，消费 live / gpu / default 队列。

```bash
# 仓库根目录；首次更新会构建包含 Celery 的镜像
docker compose -f deploy/docker-compose.dev.yml up -d --build --wait
docker compose -f deploy/docker-compose.dev.yml exec api alembic upgrade head
docker compose -f deploy/docker-compose.dev.yml exec worker celery -A app.workers.celery_app:celery_app inspect ping
```

已完成改密的任务所属用户可 GET `/api/jobs/{id}` 查询状态 / 进度 / 安全错误码，POST `/api/jobs/{id}/cancel` 取消 queued / running 的转写任务。终态取消返回 409；他人或不存在的任务统一 404。取消在数据库立即生效，执行器每秒检查并协作停止，晚到完成不能将其覆盖为 done。

业务处理器通过 `app.workers.celery_app.register_job_task` 注册异步 `handler(JobContext)`；`ctx.checkpoint(progress)` 报告 0..99 进度并检查取消。业务事务先提交 job / 资源，再用 `task.apply_async(args=[str(job.id)], task_id=str(job.id))` 发布。默认可恢复异常重试一次，退避 60 秒；最终失败可从 jobs.error 读取公开错误码，原始异常不进入接口响应。

`normalized_original(StorageService, owner_id, transcript_id)` 只经注册表 / 有效引用和 BlobStore 读取原件，提供 mono / 16kHz / pcm_s16le 临时 WAV。下载副本始终删除；WAV 成功即删，失败保留 24h，保持后续 ASR 在同一个上下文中执行。解码失败直接记录 MEDIA_DECODE_FAILED，不触发识别重试；进入上下文后的引擎异常保留原错误并可重试。

M1-5 提供运行基础与任务查询接口，实际转写创建 / ASR 处理器按 M1-6/7 接通；没有只做归一化却宣称出稿成功的生产任务。其他任务类型的资源权限映射按对应里程碑接入，当前通用查询对它们返回 404。验收见 [M1-5 自测报告](../docs/reports/m1-5.md)。

## M1-6 ASR 适配层

内部业务使用 `build_engine(provider, config, settings)` 创建适配器，并在 `normalized_original` 上下文中调用 `await engine.transcribe(AudioRef(wav), language="zh", context_prompt=None)`。返回不可变的 TranscriptResult，包含 language / duration_ms / segments；段落时间戳为整数毫秒。当前引擎只支持时间戳与语言，不支持原生流式 / 分离；M2 通过分块调用模拟流式，M4-1 接分离。

- `mock_asr`：显式用于测试，配置 delay_seconds / force_revise；静音返回空，非零 PCM 按固定标记输出确定文本，见详细设计 §8.2。
- `faster_whisper`：默认 config 为 `{model:"large-v3",compute_type:null,cpu_threads:4}`。CPU 默认 int8，CUDA 默认 float16；首次识别在线程中加载，复用当前引擎实例。显式语言、beam=5、VAD、30 秒窗口，不启用词级时间戳。

模型必须提前放在 `WHISPER_MODEL_DIR/<model>/`，包含 model.bin / config.json / tokenizer.json 及 vocabulary.txt 或 vocabulary.json。Compose 默认 `/models`，独立 `whisper_models` 卷只读挂载；空卷不会影响服务启动，首次识别返回 ENGINE_UNAVAILABLE。应用不自动下载、不回退 mock；配置错误 / 不支持的语言或分离选项返回 VALIDATION_ERROR。取消等待当前原生调用退出，释放文件后才离开归一化上下文。

显式准备模型（需联网，由操作者选定并记录模型 revision；不进入 Git）：

```bash
# 仓库根目录；准备阶段临时将模型卷挂为可写，正常 API / worker 仍只读
docker compose -f deploy/docker-compose.dev.yml run --rm --no-deps --user 0 \
  --volume alinkvoxscript-dev_whisper_models:/write-models api python -c \
  'from huggingface_hub import snapshot_download; snapshot_download("Systran/faster-whisper-large-v3", local_dir="/write-models/large-v3", allow_patterns=["model.bin", "config.json", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"])'
```

本机无 GPU 时可将仓库和目录名改为 faster-whisper-tiny / tiny 做 CPU 冒烟。CUDA 部署需要上游指定的 CUDA 12 / cuBLAS / cuDNN 9，当前开发镜像仅验收 CPU；生产 GPU 镜像归后续部署任务。模型权重与包的许可证分别登记于依赖清单。

真实模型手动验证（预先准备本机语音文件；不纳入 CI，不使用测试 stub）：

```bash
# 从 backend/ 运行；.env 中设置 WHISPER_MODEL_DIR、ASR_DEVICE 等配置
PYTHONPATH=. python tests/manual/asr_smoke.py \
  --audio /path/to/local-speech.wav --model tiny --language en --expect "known phrase"
```

脚本调用真实 ffmpeg 与适配器，断言有段落 / 预期短语及成功 WAV 清理，输出模型、设备、耗时、时长与段落 JSON。临时原始素材是显式提供的本机验收输入，不能作为产品上传路径；产品原件仍必须经过 FileRef / BlobStore。结果存 `.artifacts/`，不提交音频或权重。M1-7 已接生产处理器、段落/用量及加密配置快照；DB 引擎配置 CRUD / 热更新管理界面归 M4-6。验收见 [M1-6 自测报告](../docs/reports/m1-6.md)。

### 文件转写（M1-7）

迁移到 head 后初始化默认引擎（先按上一节准备离线模型）：

```bash
docker compose -f deploy/docker-compose.dev.yml exec api python -m app.services.engines --provider faster_whisper --model large-v3
```

命令幂等，不覆盖已有默认配置。`--provider mock_asr` 用于显式选择开发演示引擎，不代表真实识别。生产配置须设置独立 FERNET_KEY（`python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`），并备份；密钥变化会使已有引擎与排队任务快照无法解密。

完成上传后 `POST /api/transcripts {file_id,title?,language?,diarize?,folder_id?}` 返回 202 和 transcript_id/job_id。`GET /api/jobs/{id}` 查看进度，`POST /api/jobs/{id}/cancel` 取消。API 与 worker 必须连接同一数据库、Redis、存储和密钥；worker 消费 gpu 队列（CPU 开发部署也消费此队列）。未配置有效默认引擎会返回 503，不能以 mock 静默替代。

### 实时采集基础（M2-1～3）

迁移至 0007 后可 `POST /api/live-sessions {title,language?,save_audio?,diarize?,engine_id?,folder_id?}` 创建 idle 会话。主持人 `POST /api/live-sessions/{id}/start` 返回一次性 `capture_token` 和无令牌的相对 `ws_url`，同时创建 processing 转写；stop 返回 202 和 queued `live_finalize` 作业，重复 start/stop 返回 409。v1 live/ending 合计最多一个，管理员也不能控制他人会话。引擎配置在创建时加密固定。

网关必须单进程，开发镜像已固定 `--ws websockets-sansio --ws-max-size 65536 --ws-max-queue 16`，请勿增加 `--workers`。Vite 的 `/ws` 已配置 WebSocket 代理，客户端可按网页同源构造 ws/wss URL。首次部署先执行 Alembic；后台恢复完成前 start 返回 503，重启会把旧 live/ending 置 failed 并保留确认段落。

使用 `Sec-WebSocket-Protocol: capture.<token>` 连接采集 WS，不把令牌放 URL。首条在 15s 内发送 `{"type":"start","source_type":"browser","device_name":"..."}`，然后发送 S16LE/16000Hz/mono PCM（二进制，推荐 640B/20ms）。可声明 `sample_rate=16000,channels=1,format=s16le`，其他参数拒绝；单二进制消息最多 64KiB。服务端每 15s 发送 JSON ping，15s 内回复 `{"type":"pong"}`。超时 1001 断开，30s 内可续接原 PCM/VAD 状态；超过宽限 failed。补发限尚未发出的音频，不做重复音频去重。

主持人 rotate-capture-token 立即撤销旧连接；禁用/强制改密也会撤销采集。HTTP stop 或 `{"type":"stop"}` 冻结音频计数，仅原采集状态可在 30s 收尾宽限内重连；迟到音频不进缓冲。VAD 使用包内离线 Silero ONNX，按 512 样本窗口检测，累计有效语音至少 1s 且静音至少 500ms 切分，最长 12s 强制切分，ring 保留 30s。

采集基础验收记录见 [M2-1](../docs/reports/m2-1.md)、[M2-2](../docs/reports/m2-2.md)、[M2-3](../docs/reports/m2-3.md)。

### 实时识别与字幕分发（M2-4～6）

采集连接会收到 `seg_partial`（同一句按临时 ID 覆盖）、`seg_final`（按 seq 落库）、`seg_revise`（按同一 seq 替换）。使用创建时的引擎快照，不需要额外的实时模型服务。识别器只读取临时规范化 WAV，处理结束即清除。

观众连接 `/ws/live/{id}?since_seq=0`，子协议为 `bearer.<base64url(访问 JWT 的 ASCII 字节，无填充)>`。服务端按顺序发送 session_state、每页最多 500 条的 backlog、实时事件。续连传最新确认 seq，历史修正可从 HTTP 段落接口重读。观众只允许回复 JSON pong，心跳 15s/15s；4401 需重新认证，1013 需重连补拉。观众加入不授予转写记录成员权限。

本机真模型复验：在 backend 内设置 `LIVE_MODEL_DIR` 为包含 tiny 子目录的离线模型根目录，`LIVE_TEST_AUDIO` 为有声英文素材路径，运行 `pytest tests/manual/test_live_native.py -qs`。报告见 [M2-4～6](../docs/reports/m2-6.md)。

M2-7～10：stop 提交后由持有采集状态的单进程网关执行 live_finalize，检查 job 由 queued/running 到 done 或 failed。保存录音时需为会话私有临时 WAV 和转码留足空间；归档到受管存储后通过原稿件接口播放。启动恢复会将失去进程状态的会话置为失败。参见 [验收与限制](../docs/reports/m2-10.md)。

可选真模型整链路基准：设置 `REAL_PIPELINE_BENCHMARK=1`，运行 `pytest tests/manual/test_pipeline_benchmark.py -q`。需提前放置 `/tmp/m1-6-models/tiny` 与 `/tmp/m1-6-jfk.flac`；不下载模型，生成 600 秒输入后执行真实处理器，验收小于 1800 秒。素材、模型和原始日志保存在忽略目录，不进入 Git。

### M2-11～12 延迟与策略

迁移 0008 向 system_settings 补入 streaming_strategy（JSON 字符串，默认 fixed_window，备选 local_agreement），保留已有值。首次采集握手确定策略，重连沿用。管线关闭时结构化日志 live_latency 包含 session_id、两类事件从首帧和末帧到 Redis 广播的 p50/p95（毫秒）、样本数及 missed；不写录音、字幕或令牌。

在 backend 目录、隔离测试库和离线模型环境中，分别以两种 LIVE_STRATEGY 运行：

```bash
LIVE_STRATEGY=fixed_window LIVE_MODEL_DIR=/models LIVE_MODEL=tiny LIVE_DEVICE=cpu LIVE_LANGUAGE=en LIVE_TEST_AUDIO=/samples/speech.wav LIVE_REPORT_DIR=/tmp/live-eval pytest -qs tests/perf/latency.py
LIVE_STRATEGY=local_agreement LIVE_MODEL_DIR=/models LIVE_MODEL=tiny LIVE_DEVICE=cpu LIVE_LANGUAGE=en LIVE_TEST_AUDIO=/samples/speech.wav LIVE_REPORT_DIR=/tmp/live-eval pytest -qs tests/perf/latency.py
python -m tests.eval.wer /samples/reference.txt /tmp/live-eval/fixed_window.txt /tmp/live-eval/local_agreement.txt
```

LIVE_REPEAT 为循环次数，LIVE_PAD 为尾部补静音秒数，WER 的 --repeat 需与循环次数一致。评测输出含识别文本，请为每份样本单独使用私有临时目录，完成核对后清理。详见 [对比报告](../docs/reports/strategy-comparison.md)。

导出需要数据库迁移至 0011（`alembic upgrade head`），并让 Celery worker 监听 `default` 队列。开发镜像包含 PDF 所需的 Pango、HarfBuzz 和 Noto CJK 字体。升级时重建 API、worker 和前端，确认浏览器可访问 `S3_PUBLIC_ENDPOINT`。测试见 [导出与版本验收](../docs/reports/m3-8.md)。

### 文件说话人分离（可选）

开发 Compose 默认不安装模型环境。先根据 [pyannote 3.1 模型说明](https://huggingface.co/pyannote/speaker-diarization-3.1) 准备已获准使用的权重。在只读模型卷提供 /models/pyannote/config.yaml，配置中的 segmentation 和 embedding 使用容器内可访问的本地模型路径。从仓库根执行：

```bash
WITH_PYANNOTE=1 docker compose -f deploy/docker-compose.dev.yml build worker
docker compose -f deploy/docker-compose.dev.yml up -d --no-deps worker
```

后续重建 worker 需继续指定 WITH_PYANNOTE=1。该开发构建使用 CPU，并将可选依赖放入独立环境。非 Compose 部署可将 PYANNOTE_PYTHON 指向已安装 requirements-diarization.txt 的 Python 3.11 解释器。API 和 worker 应共享 WHISPER_MODEL_DIR，模型配置位于其下 pyannote/config.yaml。推理时不下载权重。真实模型与双人录音的验收条件见 [M4-1～3 报告](../docs/reports/m4-3.md)。

M4-4～6：执行 alembic upgrade head 至 0012，确保 API 与 worker 共享 FERNET_KEY，worker 监听 default。管理员登录 /admin 新增摘要引擎，测试并设为默认。OpenAI 兼容地址需包含服务要求的版本前缀，Ollama 填服务根地址。开发自测可选模拟摘要。触发策略默认手动，自动策略读取 system_settings 的 summary_trigger 和 user_summary_override:<uid>。配置页面随 M4-8 提供。见 [验收记录](../docs/reports/m4-6.md)。
