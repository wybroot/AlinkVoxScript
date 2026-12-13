# AlinkVoxScript（声笺）——智能语音识别与转写系统 · 设计文档 v1.0

> 状态：设计定稿（待开发）
> 定位：真实产品原型，本地私有部署
> 关联决策记录：设计阶段的 8 轮问答（需求、账号、ASR/LLM、实时链路、编辑导出、拾音接入、分发与归档）

---

## 1. 项目概述

### 1.1 背景与目标

AlinkVoxScript（声笺）是一个面向团队内部使用的智能语音识别与转写系统：把会议、访谈、课堂等场景的语音内容转成可编辑、可检索、可协作的文本记录。系统支持两条主线：

1. **文件转写**：上传音频/视频，异步识别，产出带时间戳（可选说话人分离）的转写稿。
2. **实时转写**：现场拾音，边说边出字；同一会话可向多台已登录的平板设备实时分发只读字幕。

### 1.2 术语表

| 术语 | 含义 |
|---|---|
| 转写记录（transcript） | 一份完整的转写内容，是所有编辑、分享、导出的载体 |
| 实时会话（live session） | 一次现场录音的从开始到结束的过程，结束后归档为一条转写记录 |
| 采集端 | 负责现场拾音并推流的设备/页面：浏览器直采页、本地采集服务、服务器拉流 |
| 观众端 | 已登录用户打开的只读实时字幕页（平板/大屏） |
| 片段（segment） | 转写的最小单位：一段连续语音对应的文本 + 起止时间 + 可选说话人 |
| 引擎（engine） | ASR 或 LLM 的具体实现配置（本地模型或云 API） |

### 1.3 明确不做（v1）

- 不对外提供 REST/API Key 开放接口（预留扩展）
- 无「公开」可见性档位，只支持「仅自己」与「指定成员」
- 不做 SRT/VTT 字幕导出、不做字幕烧录视频
- 不做自助注册（账号由管理员创建）
- 不做匿名访客码，观众端必须登录

---

## 2. 需求与范围

### 2.1 角色

| 角色 | 说明 |
|---|---|
| 管理员 | 后台管理：用户、引擎配置、用量统计、审计日志、留存策略、摘要默认行为 |
| 普通用户 | 上传转写、发起实时会话、编辑/分享自己的记录、作为观众加入他人会话 |
| 观众（普通用户的只读身份） | 加入实时会话，看实时字幕，可暂停跟随/回溯，不影响采集 |

### 2.2 功能需求

**账号与权限**
- 管理员创建账号、分配角色、启用/禁用、重置密码
- 首次登录强制修改密码
- 转写记录权限：仅自己 / 指定成员（view / edit）
- 观众加入会话：必须登录；加入即获得该会话的只读实时视图

**文件转写**
- 上传音频/视频（mp3/wav/m4a/aac/flac/mp4/mov/mkv 等），后台可配置单文件时长上限（默认不限）；单次上传字节上限默认 2048MiB，同时受用户配额约束
- 异步任务：排队 → 归一化 → ASR →（可选）说话人分离 → 入库 →（可选）自动摘要
- 进度显示、失败重试、取消
- 转写详情：音频回放与段落时间轴联动

**实时转写**
- 发起会话：选引擎、语言、是否区分说话人、是否留存音频、归档文件夹
- 伪流式识别：约 2.5s 出临时文本，VAD 断句后确认，并做回填修正
- 多端分发：任意已登录用户可通过会话链接加入只读字幕页
- 观众端：实时滚动字幕、字号可调、暂停跟随、向上回溯；查询历史字幕
- 会话结束：自动生成转写记录归档到指定文件夹；选择了留存则保存完整音频

**编辑与版本**
- 最小编辑：改文本、调时间戳、改说话人标签
- 每次编辑前自动保存版本快照；版本列表、预览、恢复
- 版本锁定：锁定后工作副本只读，需解锁后才能继续编辑

**组织与检索**
- 多层嵌套文件夹（个人所有）
- 标签 + 按标签筛选
- 标题/全文搜索、按时间排序

**AI 整理**
- 可插拔 LLM，可配置 Prompt 模板（会议纪要、待办、关键词等）
- 摘要触发方式后台可配：手动 / 自动；可按用户覆盖
- 摘要可重新生成，记录所用模型与用量

**导出**
- TXT / Markdown
- Word（docx）/ PDF

**管理后台**
- 用户管理、引擎与模型配置（ASR/LLM，密钥加密，热切换）
- 用量统计（时长、字数、引擎维度）
- 审计日志（查看/编辑/分享/锁定等敏感操作）
- 留存策略、摘要默认行为、文件上限等系统设置
- 存储用量与配额（按类型/用户）、对象存储健康与磁盘水位

### 2.3 非功能需求

| 项 | 目标 |
|---|---|
| 实时延迟 | 采集 → 采集端临时文本 ≤ 3s；采集 → 平板确认文本 ≤ 4s |
| 实时并发 | 单会话观众端 ≥ 30；同时进行中的会话由 GPU 串行队列决定（见 8.1） |
| 文件转写 | 2 小时音频在 GPU 上 ≤ 30 分钟（large-v3，含分离与否按实际） |
| 存储 | MinIO（S3 兼容）对象存储；2TB 数据盘规划；原件 30 天/播放 90 天可配；每用户默认配额 10GB |
| 隐私 | 私有部署、数据不出内网；引擎密钥加密存储；音频按策略清理 |
| 可用性 | 单机 Docker Compose 部署；WS 断线自动重连并补拉历史 |
| 浏览器要求 | HTTPS/WSS（局域网自签名证书可接受），现代 Chromium/Edge/Safari |

---

## 3. 总体架构

### 3.1 架构图

```
┌──────────────┐        HTTPS / WSS        ┌──────────────────────────────────┐
│  Vue 3 SPA   │──────────────────────────▶│  FastAPI（API + WebSocket 网关）  │
│ 管理/工作台   │                            │  JWT 鉴权 · 角色/成员权限 · 审计    │
│ 平板观众页   │                            └───────┬───────────────┬──────────┘
└──────────────┘                                    │               │
                                             ┌──────▼──────┐ ┌──────▼───────┐
                                             │ PostgreSQL  │ │    Redis     │
                                             └─────────────┘ │ 缓存/队列/PubSub│
                                                             └──────┬───────┘
             ┌──────────────────────────────────────────────────────┘
             │ Celery
┌────────────▼────────────────────────────────────────────────────────────┐
│ Worker 集群                                                              │
│  ├─ 文件转写流水线：ffmpeg 归一化 → ASR Adapter → 分离 → 段落入库         │
│  ├─ 实时会话消费者：PCM 缓冲 → VAD 切分 → 伪流式识别 → 回填 → 事件发布     │
│  ├─ LLM 摘要任务：模板渲染 → LLM Adapter → 入库                          │
│  ├─ 导出任务：docx / pdf 生成                                            │
│  └─ 定时任务：留存清理、用量汇总                                          │
└────────────┬────────────────────────────────────────────────────────────┘
             │
      ┌──────▼──────────────────┐
      │ 对象存储 MinIO（S3 兼容） │  原件、播放音频、会话录音、导出
      └─────────────────────────┘
```

### 3.2 技术选型

| 层 | 选型 | 说明 |
|---|---|---|
| 后端框架 | FastAPI + Uvicorn | 原生 async，WS 支持好，OpenAPI 自动生成 |
| ORM/迁移 | SQLAlchemy 2.0 + Alembic | 类型友好，迁移可控 |
| 数据库 | PostgreSQL 15+ | JSONB（版本快照）、可靠事务 |
| 队列/缓存 | Redis 7 + Celery | 任务队列、进度、实时事件 Pub/Sub |
| 前端 | Vue 3 + TypeScript + Vite + Pinia + Naive UI | 生态成熟，表格/表单组件齐全 |
| 实时识别（默认） | faster-whisper large-v3（CUDA，fp16/int8） | 8GB 显存可跑，多语言+方言 |
| 实时识别（备选） | FunASR / SenseVoice | 中文场景备选，可作低延迟引擎 |
| 说话人分离 | pyannote.audio 3.x | 与段落按时间交叠对齐 |
| VAD | Silero VAD | 实时断句与文件长音频切分 |
| LLM | OpenAI 兼容接口（云）+ Ollama / vLLM（本地） | 可插拔层统一 |
| 音频处理 | ffmpeg | 解封装、重采样 16kHz 单声道 |
| 对象存储 | MinIO（S3 兼容） | 原件/播放音频/会话录音/导出统一托管；预签名直传与 Range 播放；本地目录驱动仅开发用 |
| 导出 | python-docx + weasyprint | Word / PDF |
| 加密 | Fernet（引擎密钥）、bcrypt（密码） | 密钥由环境变量主密钥派生 |
| 部署 | Docker Compose | PG + Redis + API + Worker + Nginx（前端静态 + TLS 反代） |

### 3.3 部署拓扑

- 一台带 GPU（≥8GB）的服务器运行全部容器；M4 起增加独立 ASR 推理服务容器（`asr_service`），GPU 由该服务独占；Nginx 终止 TLS（局域网自签名或内部 CA），前端静态资源与 `/api`、`/ws` 反代。生产环境另起 MinIO 容器（挂载 2TB 数据盘），API/Worker 经 S3 协议访问；开发环境可用本地目录驱动。
- 现场采集机（M4 起）仅运行采集 Agent 或直接打开浏览器采集页；平板经局域网访问服务器。
- GPU 独占给 Worker（separate worker 队列），API 进程不占显存。

---

## 4. 核心子系统设计

### 4.1 音频采集层（从易到难，统一抽象）

统一的采集契约（三阶段共用）：

- 音频格式：16kHz / 16bit / 单声道 PCM（S16LE），客户端负责重采样与降混。
- 传输：`/ws/capture/{session_id}` 二进制帧（每帧 20ms = 640 字节），带采集令牌鉴权。
- 控制消息（JSON 文本帧）：`start`（含设备名、参数）、`device_info`、`stop`。
- 时间基准：服务器以「已接收采样数」为单调时钟，结合会话开始时间映射为墙钟时间，用于片段时间戳与音频落盘对齐。

**阶段 1（M2）：浏览器直采**
- 采集页用 `getUserMedia` 选择外接 USB 麦克风/声卡输入（`enumerateDevices` 展示设备列表）。
- AudioWorklet 降混为单声道 16kHz，20ms 一帧推送 WS。
- 优点：零安装；局限：浏览器设备兼容性、后台标签页节流风险（需提示保持前台/防休眠）。
- 注意：非 HTTPS 下无法调用麦克风，部署必须带 TLS（localhost 例外）。

**阶段 2（M4）：本地采集服务（Agent）**
- 现场上位机运行轻量 Python Agent（或 ffmpeg 直采封装），直接读取 WASAPI（Windows）/ ALSA（Linux）设备或调音台声卡混音输入。
- 与浏览器采集共用同一 WS 协议与令牌；协议中声明 `source_type=agent` 与设备名。
- 浏览器端退化为「监控 + 控制台」（开始/结束、看实时稿与引擎状态），抗后台节流、抗页面误关。

**阶段 3（M5，可选）：网络音频流拉取**
- 服务器用 ffmpeg 拉 RTSP/SRT 网络麦克风阵列流，解为 PCM 后直接进入同一 ingest 管线。
- 无需现场采集机；依赖网络设备配置与局域网稳定性。

**服务端 ingest 管线（三阶段共用）**

```
WS 接收 PCM → 环形缓冲（保留最近 ~30s 用于回填）
  → Silero VAD（每 20ms 帧）
  → 断句条件：静音 ≥500ms 且本段 ≥1s，或段长 ≥12s 强制切分
  → 见 4.2 伪流式识别
同时：若会话选择留存 → PCM 顺序写盘（临时 raw，仅崩溃恢复用），会话结束转 m4a 归档并登记 files
```

同一会话同时只允许一个活跃采集端（令牌单活；重连宽限 30s，令牌可轮换）。

### 4.2 实时伪流式识别

**识别策略（可插拔，两套）**

- 事件协议统一为 `partial` / `final` / `revise` 三级；两种策略映射到同一协议，下游（入库、广播、观众端）不感知差异。
- **策略 A：固定窗口 + 回填（v1 基线）**
  - `partial`（节流 2.0~2.5s / 次）：对当前未完成缓冲重识别，前端以 `seg_id` 原地替换。仅经 WS 分发，不入库。
  - `final`：VAD 断句或强制切分时，对完整片段识别；将上一段确认文本作为上下文提示（prompt）拼入，提高连贯性与标点质量。入库并广播。
  - `revise`（回填）：`final` 后，将「最近 2 段 final 合并（≤25s）」带更长上下文重识别一次；若与原文本相似度 < 阈值（如 difflib ratio < 0.95）则发布 `revise` 事件替换对应 `seg_id`。每段最多回填 1 次，标记 `revised`。
- **策略 B：LocalAgreement 稳定前缀（可插拔）**
  - 每 ~1s 对未确认缓冲重新解码，取「与上一次解码结果的单词级最长公共前缀」作为稳定文本；达到最小确认长度即按 `final`（累计文本）发出，并从缓冲中裁剪已确认部分。
  - 静音达到断句阈值或未确认缓冲超过 15s 时强制收尾，保证零丢字。
  - 优势：确认文本更稳、`revise` 更少；代价：确认按词推进，实现与调参更复杂。
- 策略随会话/引擎配置（`streaming_strategy`）；默认策略由 M2 对比实验决定（固定窗口 vs LocalAgreement：延迟 / WER / revise 频率）。

**语言**：会话开始时手动指定（默认中文普通话，可选中文/中英混合/方言/多语种），流式过程中锁定，避免短片段自动检测抖动。

**事件协议**（采集端与观众端同构，观众端无控制权）：

```json
{ "type": "seg_partial", "session_id": "...", "seg_id": "u-17",
  "text": "今天我们讨论一下", "start_ms": 12300, "end_ms": 15100 }

{ "type": "seg_final", "seq": 42, "seg_id": "f-42",
  "text": "今天我们讨论一下转写系统的架构设计。", "start_ms": 12300, "end_ms": 17400,
  "speaker": "speaker_1" /* diarize 开启且可实时判定时 */ }

{ "type": "seg_revise", "seq": 42, "seg_id": "f-42",
  "text": "……（修正后文本）", "revised": true }
```

**说话人（实时）**：实时内嵌分离成本高，v1 实时会话中说话人标注为「尽力而为」：若引擎/管线支持在线声纹聚类则输出；否则会话结束后对留存音频补跑 pyannote 并回填段落说话人。

### 4.3 实时分发层

- **会话模型**：主持人创建 `live_session`（标题、引擎、语言、分离开关、音频留存、归档文件夹），状态：`idle → live → ending → ended / failed`。
- **观众准入**：必须登录；通过会话链接加入，获得只读 WS 订阅。内部产品形态下，登录用户知道链接即可加入（记录审计）。
- **扇出**：识别管线将事件 `PUBLISH live:{session_id}` 到 Redis；每个观众 WS 处理器 `SUBSCRIBE` 后转发。30 级并发量级下 Redis Pub/Sub 足够。
- **观众端形态（澄清）**：不做原生客户端。观众端为响应式 H5 单页（可选 PWA 添加到主屏），平板、手机、桌面同一套实现；只读字幕，无音频、无重型 API，最大化终端覆盖与部署简单性。如需要「锁屏式」展示，用系统能力（iPad 引导式访问 / Android 屏幕固定），不自研 App。
- **浏览器基线**：Android Chrome/Edge 90+、iOS/iPadOS Safari 15+、微信内置浏览器（X5/WKWebView）尽力支持；不支持 IE 与老版本 Android WebView。移动优先响应式（320–1366px），使用 `dvh` 与 `safe-area-inset`，触控目标 ≥44px，横竖屏均可读。
- **渐进增强与降级**：屏幕常亮优先 Screen Wake Lock（Chrome/Edge）；iOS 不支持时用「静音循环视频」保活，仍失败提示用户调整系统设置。WS 不可用时降级为 3s 轮询 `/live-sessions/{id}/segments?since_seq=` 补拉。
- **后台与恢复**：移动浏览器切后台会挂起 WS；回前台触发重连 + 按 `since_seq` 补拉（复用 backlog 机制），不丢文本。
- **长会话渲染**：DOM 只保留最近 500 段，历史按需加载，控制内存与滚动性能。
- **入场方式**：会话链接 + 现场二维码；微信扫码要求内网域名 + 受信证书（微信对自签证书严格，纯 IP + 自签可能无法进入）。
- **迟到者与断线重连**：
  - 连接时先推 `session_state`（状态、标题、是否实时）；
  - 再按 `since_seq` 推 `backlog`（已确认段落，来自 DB）；
  - 最后订阅实时事件；客户端按 `seq`/`seg_id` 去重与覆盖。
- **平板端行为约束（重要）**：
  - 自动滚动跟随最新文本；用户可「暂停跟随」并向上回溯，**仅影响该设备的视图**，不向服务端发送暂停/背压信号；
  - 服务端持续识别、持续入库、持续广播，与任何观众端的查看行为解耦；
  - 「回到底部」按钮恢复跟随；字号/暗色模式本地存储。
- **会话结束**：停止采集 → 等待最后片段 final/回填完成 → 生成 transcript（source_type=live，folder_id 归档）→ 若留存音频则转 m4a 归档并登记 `files(live_recording)` → 触发可选自动摘要 → 状态 `ended`。观众端收到 `session_ended` 后保留回看（转为转写详情只读/按权限访问）。

### 4.4 ASR 适配层

```python
class ASREngine(Protocol):
    name: str
    capabilities: set[Capability]  # timestamps, diarization, streaming, languages, hotwords

    async def transcribe(self, audio: AudioRef, *,
                         language: str, diarize: bool,
                         context_prompt: str | None) -> TranscriptResult: ...

    def stream_session(self, cfg: StreamConfig) -> StreamSession:
        """可选能力：不支持流式的引擎由管线用分块+回填模拟。"""
```

- 内置适配器：`faster_whisper`（默认）、`funasr`、`cloud_openai_compatible`、`cloud_aliyun/xfyun`（按需）。
- 能力声明驱动 UI：引擎不支持时间戳则隐藏相关字段；不支持说话人则禁用分离开关。
- 引擎配置存 `engine_configs`（provider、参数、加密密钥），后台可改默认引擎并热切换；会话/任务创建时快照所用引擎，避免执行中切换导致不一致。
- **路线（M4）**：推理抽成独立服务 `asr_service`（独占 GPU、引擎即服务、模型空闲卸载、内部 HTTP/WS 契约），适配层增加 `remote_engine`；本地进程内实现保留给开发与测试。详见详细设计 §10.3。
- M1-6 已交付统一毫秒结果 / 能力、mock 与离线 faster-whisper 1.2.1（详细设计 §8.2）。模型按本地目录显式准备，加载 / 推理在线程中执行；当前两个适配器只声明 timestamps / languages，原生流式和分离按后续任务接入。真模型先用 tiny / CPU int8 本机验证，large-v3 / CUDA 仍需里程碑验证；验收见 reports/m1-6.md。
- 能力声明增加 `word_timestamps`；可选引入 WhisperX 式词级对齐（M5 增强，用于更精细的编辑锚点）。

### 4.5 说话人分离（文件转写）

- 任务级开关（用户上传/发起会话时勾选）。
- pyannote 输出说话人时间区间 → 与段落按时间交叠比例对齐 → 段落标注 `speaker_id`，默认命名 speaker_1/2…，用户可改名/改色。
- 模型权重本地化（HF 缓存挂载），不依赖公网。

### 4.6 LLM 摘要层

- `LLMAdapter`：OpenAI 兼容接口（含本地 Ollama/vLLM）。
- `summary_templates`：内置「会议纪要」「待办提取」「关键词」模板，可编辑/新增；生成时快照模板文本，保证可复现。
- 触发：后台设置全局默认（手动/自动），可按用户覆盖；自动触发在小任务队列执行，不阻塞转写入库。
- 输出两种模式（模板 `output_mode`）：自然语言 Markdown（默认）与结构化结果（`summary_md` + `todos[]` + `decisions[]` + `people[]` + `keywords[]`）；结构化输出用 JSON Schema 校验，非法输出置 failed 可重试。
- 记录模型、tokens、耗时。

### 4.7 编辑与版本

- 工作副本 = `segments` 当前行；编辑操作：改文本、改 start/end、改 speaker 标签。
- 每次「保存编辑会话」前生成快照：`transcript_versions.snapshot`（segments + speakers 的 JSONB），`version_no` 自增。
- 锁定：锁定当前版本后工作副本只读；解锁需显式操作并生成新版本号；恢复历史版本 = 以该快照生成新版本（不删除历史）。
- 权限：edit 权限成员可编辑；view 权限只读；所有编辑/锁定写审计日志。

### 4.8 导出

- TXT / Markdown：按段落输出，可配置是否含时间戳/说话人。
- Word（docx）：python-docx，标题 + 元信息（时长/语言/说话人列表）+ 段落；支持「无时间戳文档版」。
- PDF：先渲染 HTML（Jinja2 模板）再 weasyprint，与 Word 版式一致。
- 导出为异步任务（长文稿不阻塞请求），生成后下载链接有时效。

### 4.9 存储、留存与清理

- 所有非结构化数据（上传原件、播放音频、会话录音、导出产物）统一经对象存储（MinIO，S3 兼容）与 `files` 注册表管理，详见《存储子系统设计》与详细设计 §2/§14。
- 每类对象留存独立可配：原件默认 30 天、播放音频 90 天、导出 7 天；到期只删文件，转写文本永久保留。
- 识别用的归一化 WAV 是中间产物，任务完成即删；实时会话 PCM 仅用于崩溃恢复，收尾转码后清理。
- 实时会话：用户开始前可选是否留存音频；不留存则只保留文本。
- 后台提供存储用量看板（按类型/用户）、配额设置与 80% 磁盘告警。

### 4.10 管理后台

- 用户管理：创建（初始密码仅返回一次 + 首次改密）、列表筛选、启用/禁用、重置密码、角色；禁止禁用或降级自己。禁用、角色变更与重置密码吊销目标用户全部会话，重置不会启用禁用账号。
- 引擎配置：ASR/LLM 列表、默认引擎、密钥（写入即加密，仅显示掩码）、连通性测试。
- 用量统计：按用户/日期汇总 `usage_records`（音频时长、字数、引擎、会话数）。
- 审计日志：过滤（用户/动作/时间）、详情查看。
- 系统设置：摘要默认行为、单文件时长上限、留存策略、会话可见范围策略。
- 存储：按类型/用户的用量看板、配额设置、对象存储健康与磁盘水位告警。

### 4.11 鉴权与权限

- JWT：access 15min + refresh 7d（轮换、可吊销，存 `refresh_tokens` 哈希）。access 绑定会话记录，刷新/退出/吊销立即使对应 access 失效；旧 refresh 复用吊销该用户全部会话。首登未改密只允许登录、刷新、退出及改密；同用户名与 peer IP 五次错误密码/五分钟，第六次起 429。
- 密码：bcrypt（cost=12，随机盐）；新密码至少 8 个字符、UTF-8 最多 72 字节，不截断；首次登录 `must_change_password`。管理员通过 CLI 隐藏输入或标准输入初始化，不内置默认密码，重复初始化不重置已有账号。
- 资源权限判定顺序：owner → transcript_members(edit/view) → 拒绝。
- 采集令牌：会话内一次性+可轮换，只允许采集 WS 使用。
- 审计：登录、创建/编辑/删除/分享/锁定/导出/后台配置均记录。

---

## 5. 数据模型

> 所有表含 `created_at/updated_at`；主键 UUID；软删除仅用于 transcripts。

**users**：`id, username(uniq), display_name, password_hash, role(admin|user), status(active|disabled), must_change_password, last_login_at`

**folders**（多层嵌套，个人所有）：`id, owner_id, parent_id(null=根), name, sort_order`

**tags**：`id, owner_id, name, color`；uniq(owner_id,name)
**transcript_tags**：`transcript_id, tag_id`（联合主键）

**transcripts**：`id, owner_id, folder_id(null), title, source_type(upload|live), status(queued|processing|done|failed), language, diarize, engine_id, audio_path(null), audio_saved, audio_expires_at(null), duration_ms, char_count, current_version, deleted_at(null)`

**segments**：`id, transcript_id, seq, start_ms, end_ms, text, speaker_id(null), confidence, revised(bool)`，idx(transcript_id, seq)

**speakers**：`id, transcript_id, label, display_name(null), color`

**transcript_versions**：`id, transcript_id, version_no, snapshot(jsonb), locked(bool), created_by`，uniq(transcript_id, version_no)

**transcript_members**：`id, transcript_id, user_id, permission(view|edit), added_by`，uniq(transcript_id, user_id)

**live_sessions**：`id, host_id, title, status(idle|live|ending|ended|failed), engine_id, language, diarize, save_audio, folder_id, transcript_id(null), capture_token_hash, source_type(browser|agent|stream), started_at, ended_at`

**files**：`id, owner_id, kind(upload_original|playback_audio|live_recording|export|attachment), transcript_id(null), live_session_id(null), storage(local|s3), object_key, mime, size_bytes, sha256, ref_count, duration_ms(null), status(pending|ready|deleted), expires_at(null), deleted_at(null)`；idx(owner_id,kind)、(owner_id,sha256)、(expires_at) where ready

**file_references**：`id（上传用 upload_id）, file_id, owner_id, transcript_id(null), live_session_id(null), expires_at(null), released_at(null), created_at`。files 保持对象键唯一，去重直接复用记录；转写归属与逐引用留存由此表表达，files.ref_count 为未释放引用数、expires_at 为下一引用到期时间。配额按 owner 的唯一 ready 对象字节统计，pending 上传预留声明大小，原件清理不影响独立播放引用。已确认变更依据见 `reports/m1-11-design-change-proposal.md`。


**summaries**：`id, transcript_id, template_id, template_snapshot(text), status, content_md, model, tokens_in, tokens_out, created_by`
**summary_templates**：`id, name, prompt, is_builtin, updated_by`

**engine_configs**：`id, kind(asr|llm), provider, name, config(jsonb, 密钥加密), is_default, enabled`

**jobs**：`id, type(transcribe|live_finalize|summarize|export|cleanup), ref_id, engine_snapshot_encrypted, status, progress, error, priority(live>file), worker, started_at, finished_at`

**usage_records**：`id, user_id, kind(file|live), audio_ms, char_count, engine_id`

**audit_logs**：`id, actor_id, action, target_type, target_id, detail(jsonb), ip, user_agent`

**refresh_tokens**：`id, user_id, token_hash, expires_at, revoked_at(null)`

**system_settings**（KV）：`summary_trigger(manual|auto), file_max_hours(null=不限), storage_quota_gb, original_retention_days, playback_retention_days, export_retention_days, session_join_policy` 等

---

## 6. 接口设计

### 6.1 REST（前缀 /api）

**鉴权**
- `POST /auth/login` → `{access, refresh}`
- `POST /auth/refresh`
- `POST /auth/logout`
- `POST /auth/change-password`（首登强制）

**转写**
- `POST /uploads/init`（filename、size_bytes、sha256、content_type）→ 预签名直传；`POST /uploads/{id}/complete` → `{file_id}`（两段式上传，详见存储子系统设计 §6）
- `POST /transcripts`（file_id、title、language、diarize、folder_id）→ 202 + job
- `GET /transcripts/{id}/audio?kind=playback|original` → 302 预签名（Range 可用）
- `GET /transcripts?folder_id=&tag=&q=&sort=&page=`
- `GET /transcripts/{id}`（含 segments、speakers、版本摘要、权限信息）
- `PATCH /transcripts/{id}`（title、folder_id）
- `DELETE /transcripts/{id}`（软删）
- `PATCH /transcripts/{id}/segments/{sid}`（text、start_ms、end_ms、speaker_id）→ 先快照
- `GET /jobs/{id}`（进度、状态、错误）

**版本**
- `GET /transcripts/{id}/versions`
- `POST /transcripts/{id}/versions`（手动打快照）
- `POST /transcripts/{id}/versions/{no}/restore`
- `POST /transcripts/{id}/versions/{no}/lock` / `POST .../unlock`

**成员**
- `GET/POST/DELETE /transcripts/{id}/members`（user_id、permission）

**摘要**
- `POST /transcripts/{id}/summaries`（template_id）
- `GET /transcripts/{id}/summaries`
- `GET/POST/PATCH/DELETE /summary-templates`（管理员/内置模板只读）

**导出**
- `POST /transcripts/{id}/export`（format=md|txt|docx|pdf，含选项）→ 任务
- `GET /exports/{token}`（校验签名后 302 预签名，1h 有效）

**文件夹/标签**
- `GET/POST/PATCH/DELETE /folders`（parent_id、name、sort）
- `GET/POST/PATCH/DELETE /tags`
- `PUT /transcripts/{id}/tags`

**实时会话**
- `POST /live-sessions`（title、engine_id、language、diarize、save_audio、folder_id）
- `POST /live-sessions/{id}/start` → 返回 capture_token（给采集页/Agent）
- `POST /live-sessions/{id}/stop`
- `GET /live-sessions/{id}`（状态、当前段落 backlog）
- `GET /live-sessions/{id}/segments?since_seq=`
- WS：`/ws/capture/{id}`（采集端，令牌走 `Sec-WebSocket-Protocol: capture.<token>`）；`/ws/live/{id}`（观众端，`bearer.<base64url(jwt)>`）

**管理后台（/api/admin）**
- `GET/POST/PATCH /users`、`POST /users/{id}/reset-password`
- `GET/POST/PATCH /engines`、`POST /engines/{id}/test`
- `GET /stats/usage?from=&to=&group_by=`
- `GET /audit-logs?actor=&action=&from=&to=`
- `GET /settings`；`PATCH /settings`
- `GET /storage/stats`（存储用量、配额、磁盘水位）

### 6.2 WebSocket 协议

**采集端** `/ws/capture/{session_id}`
- C→S：二进制 PCM（16kHz/S16LE/mono/20ms）；JSON 控制：`{type:start, device_name, sample_rate, source_type}`、`{type:stop}`
- S→C：`state`、`seg_partial`、`seg_final`、`seg_revise`、`error`

**观众端** `/ws/live/{session_id}`
- C→S：`{type:hello, since_seq}`
- S→C：`session_state` → `backlog`（按 seq 页）→ 实时 `seg_partial/final/revise` → `session_ended`
- 心跳：30s ping/pong；断线指数退避重连 + 按 `since_seq` 补拉

**幂等与顺序**：`seq` 全局递增（会话内）；`partial` 用临时 `seg_id`，`final` 以正式 `seq` 落库；客户端以 `seg_id` 覆盖、以 `seq` 去重。

---

## 7. 关键流程

### 7.1 文件转写

```
上传（预签名直传 MinIO）→ 登记 files + 建 transcript(queued) → Celery(transcribe)
Worker: ffmpeg 抽取音轨/归一化 → ASR（分块/VAD）→（可选）pyannote 对齐
      → 生成播放音频 m4a（48kbps）入对象存储 → segments/speakers 入库 → transcript(done) →（可选）自动摘要
前端：轮询/订阅 job 进度；详情页经预签名 URL 回放（m4a）+ 时间轴联动
```

### 7.2 实时会话（含平板分发）

```
主持人创建会话 → 采集端（浏览器/Agent）凭令牌接入 WS
  PCM → 环形缓冲 + VAD → partial（节流）→ Redis PubSub → 各观众 WS
  VAD 断句 → final（带上下文）→ 入库 → 广播
  final 后 → 最近 2 段合并重识别 → revise → 广播
观众（已登录）：WS 接入 → session_state + backlog → 实时字幕（独立滚动/暂停跟随）
会话结束 → 收尾 final/回填 → 生成 transcript 归档文件夹 → 可选摘要 → ended
```

### 7.3 编辑/锁定

```
用户保存编辑 → 校验权限(edit) → 生成版本快照 N → 更新 segments
锁定版本 N → 工作副本只读（PATCH 拒绝）
解锁 → 生成版本 N+1（内容不变）→ 继续编辑
恢复版本 K → 以快照生成新版本 N+2（历史保留）
```

---

## 8. 非功能与实现约定

### 8.1 队列与 GPU

- 实时会话消费者优先于文件转写（priority 字段），避免现场卡顿。
- GPU 推理并发 = 1；实时会话占用期间，文件任务排队等待（进度显示「排队中」）。M4 起由独立 ASR 服务仲裁（模型队列 + 空闲卸载），API/Worker 通过内部接口调用。
- 若需要同时多会话，后续引入多 GPU 或云 API 引擎分流（适配层已预留）。

### 8.2 容量估算

- 归一化 WAV 仅作识别中间产物（115MB/h），成功即删；长期只保留播放音频 m4a 48kbps ≈ 22MB/h 与原件（默认 30 天）。
- 500 用户 × 10 小时/月：播放音频约 108GB/月（90 天留存约 324GB 稳态）、原件约 144GB/月（30 天留存约 144GB 稳态），合计约 470GB；视频原件按 1.2GB/h 计，占比 10% 时约 +600GB。
- 规划：2TB 数据盘可覆盖 ≤500 用户且视频占比 ≤15–20%；超限时将 MinIO 存储卷切换至 NAS/外部 S3（只改配置）。详见存储子系统设计 §10。

### 8.3 安全与审计

- 全站 HTTPS/WSS；引擎密钥 Fernet 加密，主密钥来自环境变量。
- 密码 bcrypt；登录失败限速；JWT 短时效 + refresh 轮换。
- 审计覆盖所有敏感写操作与后台变更；日志不可由普通用户删改。

### 8.4 容错

- 上传/转写任务可重试（幂等以 job + transcript 状态判断）。
- WS 断线：采集端 30s 宽限重连；观众端补拉 backlog；会话中途失败标记 `failed` 并保留已确认内容。
- ffmpeg 与 ASR 失败分级：归一化失败直接失败；可恢复的识别 / 存储执行异常重试 1 次（60 秒）后置 `failed` 并给出安全错误码。任务状态持久化于 jobs，归一化 WAV 成功即删、失败保留 24h；取消协作停止且不能被晚到成功覆盖。

---

## 9. 里程碑与开发计划

| 阶段 | 内容 | 验收标准 |
|---|---|---|
| **M1 基础骨架** | 项目脚手架、Docker Compose、存储子系统（MinIO + files 注册表 + 播放转码）、鉴权（管理员建号/首登改密）、上传→ffmpeg→faster-whisper→段落入库、列表/详情/回放 | 上传 10 分钟音频，30 分钟内出可编辑转写稿；原件 30 天策略与配额生效 |
| **M2 实时基础** | 会话模型、浏览器直采、伪流式（partial/final/revise）、流式策略对比（固定窗口 vs LocalAgreement）、观众 WS、观众页（平板/手机，滚动/暂停跟随/回溯/常亮）、会话归档 | 现场录音 5 分钟，平板 4s 内看到确认文本；暂停回溯不影响采集；手机与平板均可正常观看；产出策略对比报告并定默认 |
| **M3 协作与组织** | 最小编辑、版本锁定、成员分享、多层文件夹、标签、MD/Word/PDF 导出 | 全流程：上传→编辑→分享→版本恢复→导出 |
| **M4 增强与后台** | 说话人分离（文件）、LLM 摘要（含结构化输出）、管理后台（用户/引擎/统计/审计/设置）、留存清理、本地采集 Agent、ASR 推理服务独立化 | 管理员通过后台切换引擎无需重启；分离+摘要可用；ASR 服务故障可回退；结构化摘要字段完整 |
| **M5 可选** | 网络音频流拉取、FunASR 实时引擎、方言/热词增强、多端大屏模式 | 按需求排期 |

**建议目录结构**

```
AlinkVoxScript/
├── backend/
│   ├── app/
│   │   ├── api/            # 路由：auth, transcripts, live, admin, export
│   │   ├── core/           # 配置、安全、审计
│   │   ├── models/         # SQLAlchemy
│   │   ├── schemas/        # Pydantic
│   │   ├── services/       # asr/, llm/, diarization/, live/, export/, storage/
│   │   ├── workers/        # Celery 任务
│   │   └── ws/             # capture / viewer 网关
│   ├── alembic/
│   └── tests/
├── frontend/               # Vue 3 + Vite（工作台、实时页、平板页、后台）
├── agent/                  # M4 本地采集服务
├── deploy/                 # docker-compose.yml, nginx, 证书脚本
└── docs/
```

---

## 10. 风险与开放问题

| 风险/问题 | 说明 | 对策 |
|---|---|---|
| 浏览器直采的稳定性 | 后台标签页节流、设备切换导致断流 | 提示保持前台；M4 提供 Agent；WS 自动重连 |
| 实时说话人识别 | 在线聚类成本高、准确率波动 | v1 会后对留存音频补跑分离；文档中标注「尽力而为」 |
| 伪流式回填体验 | 已确认文本被修正可能让观众困惑 | `revise` 高亮 1.5s 过渡动画；限制每段 1 次 |
| 8GB 显存并发 | 实时会话期间文件任务全部排队 | 优先级队列；后续多 GPU / 云引擎分流 |
| 方言覆盖 | whisper 对方言支持因语言而异 | 语言选择中标注方言支持等级；可接云厂商方言引擎 |
| 平板并发规模 | 单会话 30+ 观众 | Redis Pub/Sub 扇出；压测后决定是否上 Redis Stream |
| 存储增长 | 视频原件与历史音频累积，磁盘写满 | MinIO + 分层留存（原件 30 天/播放 90 天）+ 配额 + 80% 告警；容量规划见存储子系统设计 §10 |
| 会话加入策略 | 「必须登录即可加入」是否足够 | 采用登录可见；如需名单制，加 `session_members` |
| 开源许可证合规 | 引入 AGPL 代码或模型许可不明的组件 | 只依赖 MIT/Apache 库；成品项目只借鉴思路不复制代码；引入前登记许可证核查 |

---

## 11. 同类参考与选型依据

调研范围覆盖开源生态三层：ASR 引擎、流式框架、成品应用。原则：**能力层全部复用，产品层保持差异化**。

| 项目 | 形态 | 借鉴点 | 采纳方式 | 许可 |
|---|---|---|---|---|
| faster-whisper | 推理实现（CTranslate2） | 速度与精度平衡 | 直接依赖（默认引擎） | MIT |
| FunASR / SenseVoice | 中文 ASR | 流式 Paraformer、方言支持 | 适配器接入（M4/M5） | 代码 MIT；模型权重许可单独确认 |
| Silero VAD | 语音活动检测 | 低延迟断句 | 直接依赖 | MIT |
| pyannote-audio | 说话人分离 | 聚类与对齐 | 直接依赖（模型需同意条款） | MIT |
| whisper_streaming | 流式识别策略 | **LocalAgreement 稳定前缀** | 策略 B 的算法参考，自行实现 | MIT |
| WhisperLive | WebSocket 推流 | 采集→服务端→多端广播模式 | 交互与协议参考 | MIT |
| RealtimeSTT | 实时管线 | preview/refine 两级文本 | 与我们的 partial/final 同构，参数参考 | Apache-2.0 |
| whisper-asr-webservice | 引擎服务 | 引擎即服务、空闲卸载、鉴权 | **M4 ASR 服务化**参考 | MIT |
| Vexa | 会议机器人 | Postgres + Redis + 独立转写服务 | 架构验证（与我们同构） | Apache-2.0 |
| Meetily | 桌面会议记录 | 本地模型 + Ollama 摘要、模板 UX | 产品思路参考 | MIT |
| minutes | 本地转写流水线 | 结构化 Markdown/YAML 摘要 | **结构化摘要**字段设计 | MIT |
| Scriberr / Whishper | 自托管 Web 转写 | 任务队列 + Web UI 形态 | 仅思路参考，不复制代码 | AGPL 系，需核实 |

**结论与新增决策**

1. 编码、采集、推理、VAD、分离、对齐全部复用成熟组件，不自研；唯一保留的算法空间是流式策略。
2. 流式策略可插拔：A 固定窗口 + 回填（基线）/ B LocalAgreement；M2 对比实验定默认（延迟、WER、revise 频率）。
3. 摘要支持结构化输出（`todos/decisions/people`），为「待办提取」提供数据基础。
4. M4 将 ASR 推理抽为独立服务（`asr_service`），支撑多引擎、云/本地混合与 GPU 仲裁。
5. 产品差异化保持不变并向深做：多用户权限与审计、平板实时分发、转写稿版本化协作——开源生态中基本空白。
6. 许可证红线：AGPL 系项目只借鉴思路；引入任何新依赖前登记许可证核查。


### 11.1 Sprint 0 核查记录

- 参考项目仅用于验证架构与算法思路，Sprint 0 未引入它们的代码、模型或运行依赖。
- 已核查：[whisper_streaming](https://github.com/ufal/whisper_streaming)（MIT，LocalAgreement 参考）、[WhisperLive](https://github.com/collabora/WhisperLive)（MIT，WS 交互参考）、[RealtimeSTT](https://github.com/KoljaB/RealtimeSTT)（Apache-2.0，预览/确认文本参考）、[whisper-asr-webservice](https://github.com/ahmetoner/whisper-asr-webservice)（MIT，M4 服务边界参考）。
- 项目源码许可不涵盖模型权重、FFmpeg 或传递依赖。未来引入时须按具体版本再次核查；Scriberr / Whishper 保持仅思路参考。
- 本期实际依赖登记见 [dependency-licenses.md](dependency-licenses.md)，包版本以锁文件为准。

### 11.2 M2-1～3 实现补充

网关按详细设计 §17.1 仅运行一个进程，开始操作通过数据库事务锁限制 live/ending 合计一个；重启先恢复旧会话，完成前拒绝 start。会话创建时加密固定引擎配置，迁移 0007 增加快照列。采集 WS 令牌只走子协议，重连宽限 30s 复用样本时钟和 Silero 循环状态，stop 后冻结音频。最小 1s 按有效语音计算，满足 U-LIVE-03；完整补充与阶段边界见 [实现约定](reports/m2-capture-design-clarifications.md) 和 [验收报告](reports/m2-3.md)。

M2-11～12 已实现按会话计时与可选 LocalAgreement，保留固定窗口为默认；首次采集按 `system_settings.streaming_strategy` 选定，断线期间不变。实测口径、配置和正式验收限制见 [策略对比](reports/strategy-comparison.md)。
