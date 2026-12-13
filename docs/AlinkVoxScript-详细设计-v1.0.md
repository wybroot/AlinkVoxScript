# AlinkVoxScript（声笺）· 详细设计 v1.0

> 上游文档：`docs/AlinkVoxScript-系统设计-v1.0.md`（总体设计与决策依据）
> 本文档把总体设计细化到可开发粒度：DDL、接口契约、WS 协议、算法参数、权限矩阵、配置项。
> 与总设不一致处，以本文标注的「澄清」为准，并在 PR 中同步回总设。

---

## 1. 模块结构与依赖

### 1.1 后端（backend/）

```
app/
├── main.py                 # FastAPI 应用装配、路由注册、异常处理
├── core/
│   ├── config.py           # 环境变量与 DB settings 加载
│   ├── security.py         # JWT、bcrypt、Fernet、令牌签发/校验
│   ├── deps.py             # 依赖注入：当前用户、权限判定、DB 会话
│   ├── errors.py           # 错误码枚举 + 统一异常 → HTTP 响应
│   ├── logging.py          # structlog 配置
│   └── pagination.py       # 分页参数与响应封装
├── models/                 # SQLAlchemy 2.0 ORM（user.py / transcript.py / live.py / admin.py ...）
├── schemas/                # Pydantic v2：请求/响应模型
├── api/
│   ├── auth.py             # /api/auth/*
│   ├── transcripts.py      # 转写 CRUD、段落批量编辑、版本、成员、说话人、标签
│   ├── folders.py          # /api/folders
│   ├── tags.py             # /api/tags
│   ├── live.py             # /api/live-sessions/*
│   ├── summaries.py        # 摘要与模板
│   ├── exports.py          # 导出任务与下载
│   ├── jobs.py             # /api/jobs/{id}
│   └── admin.py            # /api/admin/*
├── services/
│   ├── asr/
│   │   ├── base.py         # ASREngine 协议、能力枚举、数据结构
│   │   ├── faster_whisper.py
│   │   ├── funasr.py
│   │   ├── cloud_openai_compat.py
│   │   └── registry.py     # 从 engine_configs 构建适配器（缓存+热更新）
│   ├── llm/                # base.py（协议）、openai_compat.py、ollama.py
│   ├── diarization/        # pyannote 封装、段落对齐
│   ├── live/
│   │   ├── pipeline.py     # VAD 切分、partial/final/revise 调度
│   │   ├── broadcaster.py  # Redis PUBLISH 封装
│   │   └── finalizer.py    # 会话收尾：音频归档、状态流转
│   ├── media.py            # ffprobe/ffmpeg 封装
│   ├── storage/            # BlobStore（local/s3-MinIO）、files 注册表、配额、生命周期
│   ├── transcript.py       # 快照、版本、锁定业务
│   ├── summary.py          # 模板渲染、触发策略解析
│   ├── export/             # md/txt/docx/pdf 渲染
│   ├── retention.py        # 留存清理
│   └── audit.py            # 审计写入
├── ws/
│   ├── capture.py          # /ws/capture/{session_id}
│   └── viewer.py           # /ws/live/{session_id}
└── workers/
    ├── celery_app.py       # 队列定义：default / gpu / live
    ├── transcribe.py       # 文件转写流水线
    ├── summarize.py
    ├── export.py
    └── maintenance.py      # 定时任务：留存清理、用量汇总
```

### 1.2 前端（frontend/src/）

```
├── api/                    # axios 封装 + 各域 API 模块（类型由后端 OpenAPI 生成或手写）
├── stores/                 # Pinia：auth、transcripts、liveSession、viewer
├── router/                 # 路由与守卫（登录、管理员）
├── composables/            # useAudioPlayer、useCaptureWorklet、useLiveSocket、useFollowScroll
├── components/             # AudioPlayer、SegmentList、VersionPanel、MemberPanel、FolderTree、Waveform
├── views/
│   ├── LoginView.vue
│   ├── WorkbenchView.vue   # 文件夹树 + 列表 + 标签筛选 + 上传入口
│   ├── TranscriptView.vue  # 详情：播放器 + 段落 + 编辑 + 版本 + 成员 + 摘要 + 导出
│   ├── LiveHostView.vue    # 实时控制台：设备选择、开始/结束、波形、实时稿
│   ├── LiveViewerView.vue  # 平板观众页：字幕流 + 跟随开关 + 字号
│   ├── SettingsView.vue    # 个人：改密
│   └── admin/              # Users / Engines / Stats / Audit / Settings
```

M4 起新增独立部署单元 `asr_service/`（FastAPI + 模型运行时，独占 GPU）：模型加载/卸载、HTTP/WS 推理接口；backend 适配层增加 `remote_engine`，本地进程内实现仅用于开发与测试。详见 §10.3。

---

## 2. 数据库详细设计

PostgreSQL 15。扩展：`pgcrypto`（gen_random_uuid）、`pg_trgm`（搜索）。所有时间列为 `timestamptz`。

### 2.1 DDL

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  username varchar(64) NOT NULL UNIQUE,
  display_name varchar(64) NOT NULL,
  password_hash varchar(255) NOT NULL,
  role varchar(16) NOT NULL DEFAULT 'user' CHECK (role IN ('admin','user')),
  status varchar(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  must_change_password boolean NOT NULL DEFAULT true,
  last_login_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE folders (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  parent_id uuid REFERENCES folders(id) ON DELETE CASCADE,
  name varchar(64) NOT NULL,
  sort_order integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_folders_owner_parent ON folders(owner_id, parent_id);

CREATE TABLE tags (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name varchar(32) NOT NULL,
  color varchar(16) NOT NULL DEFAULT '#64748b',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (owner_id, name)
);

CREATE TABLE transcripts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  folder_id uuid REFERENCES folders(id) ON DELETE SET NULL,
  title varchar(255) NOT NULL,
  source_type varchar(16) NOT NULL CHECK (source_type IN ('upload','live')),
  status varchar(16) NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','processing','done','failed')),
  language varchar(16) NOT NULL DEFAULT 'zh',
  diarize boolean NOT NULL DEFAULT false,
  engine_id uuid,                      -- 逻辑引用 engine_configs，不设外键（引擎可删）
  audio_path text,
  audio_saved boolean NOT NULL DEFAULT true,
  audio_expires_at timestamptz,
  duration_ms integer NOT NULL DEFAULT 0,
  char_count integer NOT NULL DEFAULT 0,
  current_version integer NOT NULL DEFAULT 1,
  deleted_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_transcripts_owner ON transcripts(owner_id, deleted_at);
CREATE INDEX idx_transcripts_folder ON transcripts(folder_id);
CREATE INDEX idx_transcripts_title_trgm ON transcripts USING gin (title gin_trgm_ops);

CREATE TABLE transcript_tags (
  transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
  tag_id uuid NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  PRIMARY KEY (transcript_id, tag_id)
);

CREATE TABLE speakers (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
  label varchar(32) NOT NULL,
  display_name varchar(64),
  color varchar(16) NOT NULL DEFAULT '#0ea5e9',
  UNIQUE (transcript_id, label)
);

CREATE TABLE segments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
  seq integer NOT NULL,
  start_ms integer NOT NULL,
  end_ms integer NOT NULL,
  text text NOT NULL,
  speaker_id uuid REFERENCES speakers(id) ON DELETE SET NULL,
  confidence real,
  revised boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (transcript_id, seq),
  CHECK (end_ms > start_ms)
);
CREATE INDEX idx_segments_trgm ON segments USING gin (text gin_trgm_ops);

CREATE TABLE transcript_versions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
  version_no integer NOT NULL,
  snapshot jsonb NOT NULL,          -- {segments:[...], speakers:[...], locked}
  locked boolean NOT NULL DEFAULT false,
  created_by uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (transcript_id, version_no)
);

CREATE TABLE transcript_members (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  permission varchar(8) NOT NULL CHECK (permission IN ('view','edit')),
  added_by uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (transcript_id, user_id)
);

CREATE TABLE live_sessions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  host_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title varchar(255) NOT NULL,
  status varchar(16) NOT NULL DEFAULT 'idle'
    CHECK (status IN ('idle','live','ending','ended','failed')),
  engine_id uuid,
  language varchar(16) NOT NULL DEFAULT 'zh',
  diarize boolean NOT NULL DEFAULT false,
  save_audio boolean NOT NULL DEFAULT true,
  folder_id uuid REFERENCES folders(id) ON DELETE SET NULL,
  transcript_id uuid REFERENCES transcripts(id) ON DELETE SET NULL,
  capture_token_hash varchar(255),
  engine_snapshot_encrypted text, -- M2-1：创建时用 Fernet 固定引擎配置；历史可空
  source_type varchar(16) CHECK (source_type IN ('browser','agent','stream')),
  started_at timestamptz,
  ended_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE files (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind varchar(24) NOT NULL
    CHECK (kind IN ('upload_original','playback_audio','live_recording','export','attachment')),
  transcript_id uuid REFERENCES transcripts(id) ON DELETE SET NULL,
  live_session_id uuid REFERENCES live_sessions(id) ON DELETE SET NULL,
  storage varchar(8) NOT NULL CHECK (storage IN ('local','s3')),
  object_key text NOT NULL,
  mime varchar(128),
  size_bytes bigint NOT NULL,
  sha256 char(64) NOT NULL,
  ref_count integer NOT NULL DEFAULT 1,
  duration_ms integer,
  status varchar(16) NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','ready','deleted')),
  expires_at timestamptz,
  deleted_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (storage, object_key)
);
CREATE INDEX idx_files_owner_kind ON files(owner_id, kind);
CREATE INDEX idx_files_transcript ON files(transcript_id);
CREATE INDEX idx_files_sha ON files(owner_id, sha256);
CREATE INDEX idx_files_expiry ON files(expires_at) WHERE status = 'ready';

-- 一次上传/产物持有一个引用；去重后多条引用指向同一个 files 对象。
CREATE TABLE file_references (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), -- 上传使用 upload_id，保证 complete 幂等
  file_id uuid NOT NULL REFERENCES files(id) ON DELETE RESTRICT,
  owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  transcript_id uuid REFERENCES transcripts(id) ON DELETE SET NULL,
  live_session_id uuid REFERENCES live_sessions(id) ON DELETE SET NULL,
  expires_at timestamptz,
  released_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_file_refs_file ON file_references(file_id);
CREATE INDEX idx_file_refs_owner ON file_references(owner_id);
CREATE INDEX idx_file_refs_transcript ON file_references(transcript_id);
CREATE INDEX idx_file_refs_live ON file_references(live_session_id);
CREATE INDEX idx_file_refs_expiry ON file_references(expires_at) WHERE released_at IS NULL;


CREATE TABLE summary_templates (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name varchar(64) NOT NULL UNIQUE,
  prompt text NOT NULL,
  output_mode varchar(16) NOT NULL DEFAULT 'md' CHECK (output_mode IN ('md','structured')),
  is_builtin boolean NOT NULL DEFAULT false,
  updated_by uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE summaries (
  source_version integer, -- 0014：生成摘要时读取的稿件版本，旧数据未知
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
  template_id uuid REFERENCES summary_templates(id) ON DELETE SET NULL,
  template_snapshot text NOT NULL,
  status varchar(16) NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','running','done','failed')),
  content_md text,
  structured jsonb,
  model varchar(128),
  tokens_in integer,
  tokens_out integer,
  created_by uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE engine_configs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind varchar(8) NOT NULL CHECK (kind IN ('asr','llm')),
  provider varchar(64) NOT NULL,     -- faster_whisper | funasr | openai_compat | ollama
  name varchar(64) NOT NULL UNIQUE,
  config_encrypted text NOT NULL,    -- Fernet(JSON)，含密钥等敏感字段
  config_preview jsonb NOT NULL DEFAULT '{}',  -- 脱敏后的展示字段
  is_default boolean NOT NULL DEFAULT false,
  enabled boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_engine_default ON engine_configs(kind) WHERE is_default;

CREATE TABLE jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  type varchar(32) NOT NULL
    CHECK (type IN ('transcribe','live_finalize','summarize','export','cleanup')),
  ref_id uuid NOT NULL,
  engine_snapshot_encrypted text, -- M1-7：Fernet 固化创建时配置，非转写/历史任务可空
  status varchar(16) NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','running','done','failed','canceled')),
  progress integer NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
  error text,
  priority integer NOT NULL DEFAULT 0,
  worker varchar(128),
  started_at timestamptz,
  finished_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_jobs_status ON jobs(status, priority DESC, created_at);

CREATE TABLE usage_records (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind varchar(8) NOT NULL CHECK (kind IN ('file','live')),
  audio_ms integer NOT NULL,
  char_count integer NOT NULL,
  engine_id uuid,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_usage_user_time ON usage_records(user_id, created_at);
CREATE INDEX idx_usage_time ON usage_records(created_at);

CREATE TABLE audit_logs (
  id bigserial PRIMARY KEY,
  actor_id uuid REFERENCES users(id) ON DELETE SET NULL,
  action varchar(64) NOT NULL,      -- auth.login / transcript.update / member.add / admin.engine.update ...
  target_type varchar(32),
  target_id uuid,
  detail jsonb NOT NULL DEFAULT '{}',
  ip inet,
  user_agent text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_time ON audit_logs(created_at);
CREATE INDEX idx_audit_actor ON audit_logs(actor_id, created_at);

CREATE TABLE refresh_tokens (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash varchar(255) NOT NULL UNIQUE,
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE system_settings (
  key varchar(64) PRIMARY KEY,
  value jsonb NOT NULL,
  updated_by uuid REFERENCES users(id) ON DELETE SET NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
```

### 2.2 约定与约束说明

- 去重直接复用 files 记录；业务关联与独立留存以 `file_references` 为准。`files.transcript_id/live_session_id` 仅兼容保留，不作为完整关联来源。
- `files.ref_count` 为未释放引用数；ready 对象的 `expires_at` 是未释放且有期限引用的最早到期时间，用于清理调度。具体访问有效期以引用为准。
- 同一 owner 的上传、引用绑定/释放与产物登记先锁 users 行；多用户清理按 owner UUID 排序加锁，避免配额与去重并发竞态。
- M1-11 的迁移提前建立 files 外键所需 folders/transcripts/live_sessions 完整设计表，以及存储设置/审计表；对应业务 API 仍按各任务实施。


- 引擎引用不设外键：引擎删除后历史记录保留 `engine_id` 原值，展示为「已删除引擎」。
- 快照 JSONB 结构：`{ "segments": [{id,seq,start_ms,end_ms,text,speaker_label,confidence,revised}], "speakers": [{label,display_name,color}], "locked": bool }`（快照内理论使用 `speaker_label` 二义唯一，避免跨表 id）。
- 软删除仅 `transcripts.deleted_at`；列表、详情默认过滤。DELETE /api/transcripts/{id} 仅所有者可执行，排队中或处理中返回 409，成功返回 204。删除后成员、关联任务、实时历史入口不可再读取；文件夹非空判定排除已删除稿。对象引用处理见存储设计 §8。
- `segments.text` 全文检索用 trigram `ILIKE '%q%'`（中文分词成本高，v1 用 trigram）。
- **files 为所有非结构化对象的唯一事实源**：原件、播放音频、会话录音、导出、附件均登记于此；`transcripts.audio_path` 仅为历史兼容字段，新逻辑以 `files(kind=playback_audio, transcript_id)` 定位播放音频。

---

## 3. 通用约定

### 3.1 鉴权

- 所有 `/api/*`（除 `auth/login`、`auth/refresh`）要求 `Authorization: Bearer <access_token>`。
- WS：令牌通过 `Sec-WebSocket-Protocol` 子协议传递（观众 `bearer.<base64url(jwt)>`、采集 `capture.<token>`），不使用 URL 查询参数（避免进访问日志）；采集令牌为会话级令牌，非 JWT。
- access TTL 15min；refresh TTL 7d，刷新即轮换；旧 refresh 再次使用视为泄露，吊销该用户全部 refresh 并记审计。

### 3.2 响应与错误

成功直接返回资源 JSON；列表统一分页封套：

```json
{ "items": [], "total": 0, "page": 1, "page_size": 20 }
```

错误统一封套（HTTP 状态码 + 业务码）：

```json
{ "code": "VERSION_CONFLICT", "message": "当前版本已被他人更新，请刷新后重试", "detail": {} }
```

### 3.3 错误码表

| code | HTTP | 说明 |
|---|---|---|
| AUTH_INVALID_CREDENTIALS | 401 | 用户名或密码错误 |
| AUTH_TOKEN_INVALID | 401 | access 过期/无效，前端触发刷新 |
| AUTH_TOKEN_REVOKED | 401 | refresh 被吊销（复用检测） |
| ACCOUNT_DISABLED | 403 | 账号被禁用 |
| MUST_CHANGE_PASSWORD | 403 | 必须先改密 |
| FORBIDDEN | 403 | 无权限 |
| NOT_FOUND | 404 | 资源不存在或不可见 |
| VALIDATION_ERROR | 422 | 参数校验失败 |
| VERSION_CONFLICT | 409 | 编辑基线版本不一致 |
| VERSION_LOCKED | 423 | 工作副本已锁定 |
| FOLDER_NOT_EMPTY | 409 | 文件夹非空，禁止删除 |
| TAG_DUPLICATE | 409 | 标签名重复 |
| FILE_FORMAT_UNSUPPORTED | 415 | 格式不在白名单或 ffprobe 识别失败 |
| FILE_TOO_LARGE | 413 | 超过后台配置上限 |
| STORAGE_QUOTA_EXCEEDED | 413 | 超出用户存储配额 |
| STORAGE_BACKEND_UNAVAILABLE | 503 | 对象存储不可达 |
| UPLOAD_NOT_FOUND | 404 | 上传会话不存在 |
| UPLOAD_INCOMPLETE | 409 | 上传未完成或校验失败 |
| FILE_EXPIRED | 410 | 文件已过期清理 |
| ENGINE_UNAVAILABLE | 503 | 引擎不可用/未配置默认引擎 |
| ENGINE_TEST_FAILED | 422 | 引擎连通性测试失败 |
| SESSION_STATE_INVALID | 409 | 会话状态不允许该操作（如已结束仍 start） |
| LIVE_CONCURRENCY_LIMIT | 409 | 已有进行中的实时会话（v1 上限 1，见 §17.2） |
| LIVE_BACKEND_UNAVAILABLE | 503 | 实时状态后端不可用或网关重启恢复尚未完成 |
| TRANSCRIPT_PROCESSING | 409 | 转写记录处理中，禁止编辑/导出等操作（见 §17.3） |
| CAPTURE_TOKEN_INVALID | 401 | 采集令牌错误或已被占用 |
| SESSION_CAPTURE_BUSY | 409 | 已有活跃采集端（30s 宽限内除外） |
| RATE_LIMITED | 429 | 登录/接口限流 |
| FILE_REFERENCE_UNAVAILABLE | 409 | 没有可用于创建转写的空闲上传引用 |
| INTERNAL_ERROR | 500 | 未捕获异常（记录 trace id） |

### 3.4 时间与标识

- 全部 UUIDv4；`seq` 为会话/转写内自增整数；时间戳毫秒整数 `start_ms/end_ms`（相对音频开头）。
- 所有接口时间字段 ISO8601（带时区）。

### 3.5 Sprint 0 健康检查

`GET /healthz` 无需鉴权，同时探测 PostgreSQL（`SELECT 1`）与 Redis（`PING`），各探测超时 3 秒。正常返回 HTTP 200 `{"status":"ok","checks":{"database":true,"redis":true}}`；依赖异常返回 HTTP 503，`status="unavailable"`，相应检查为 false。响应不包含连接串与异常文本。HTTP 响应携带 `X-Trace-ID`；未知异常的错误封套 `detail.trace_id` 与该响应头一致。

---

## 4. REST 接口契约

> 以下为字段级契约；完整 OpenAPI 由 FastAPI 自动生成，前端类型以其为准。

### 4.1 鉴权 `/api/auth`

| 方法/路径 | 请求 | 响应 |
|---|---|---|
| POST /login | `{username, password}` | `{access_token, refresh_token, user:{id,username,display_name,role,must_change_password}}` |
| POST /refresh | `{refresh_token}` | `{access_token, refresh_token, user}`，user 与 login 相同 |
| POST /logout | `{refresh_token}` | 204，吊销当前会话（须与 Bearer 对应） |
| POST /change-password | `{old_password, new_password}` | 204；成功后 `must_change_password=false` |
| GET /me | — | 当前用户信息 |

登录限流：同用户名+IP 5 次失败/5 分钟 → 429，审计 `auth.login_failed`。

#### M1-2 会话与鉴权实现约定

- access 使用 HS256，包含 sub（用户 UUID）、sid（refresh_tokens.id）、type=access、iat、exp；严格校验签名、类型、必需字段及过期时间。refresh 为随机不透明令牌，数据库仅存 SHA-256 哈希，迁移 0003 建立 refresh_tokens，字段沿用 §2 DDL。
- 每次鉴权读取当前用户状态和 sid 对应的会话记录；禁用立即返回 ACCOUNT_DISABLED。刷新、退出或吊销会话后，对应 access 也立即失效。刷新轮换返回与登录相同的字段；旧 refresh 复用会吊销该用户全部会话，提交吊销及 auth.refresh_reuse 审计后返回 AUTH_TOKEN_REVOKED。
- 同一用户的登录签发、刷新、退出、改密通过用户行锁串行化；并发刷新同一令牌只有一次成功，另一次按复用处理，成功方的新会话也被吊销。
- must_change_password=true 时只允许登录、刷新、退出及修改密码；/me 与业务鉴权依赖 CurrentUser 均返回 MUST_CHANGE_PASSWORD。改密校验原密码和新密码规则，成功清除标志，保留当前会话并吊销其他会话。登录/退出/改密分别记录 auth.login、auth.logout、auth.change_password；不记录密码或令牌。
- 限流使用实际连接的 peer IP，不信任客户端 X-Forwarded-For；开发启动显式关闭 Uvicorn proxy headers，未来反向代理上线须另行定义可信代理。用户名与 IP 的哈希为 Redis 键；首次失败起 300 秒内累计 5 次错误凭据，第 6 次起返回 RATE_LIMITED，成功登录清零。PostgreSQL 事务级 advisory lock 串行化该键的检查与计数，跨 API 进程并发也不能穿透阈值。拒绝登录同样记录 auth.login_failed。
- HTTP 会话服务显式提交成功写入及失败审计；请求结束关闭数据库会话并回滚未提交事务。已有 local BlobStore 签名能力 URL 沿用存储设计的例外，不使用此 Bearer 依赖；后续业务端点必须接入 CurrentUser。

#### M1-1 密码与初始化约定

- 用户模型与 users DDL 沿用 Sprint 0，无新增表结构。密码使用 pyca/bcrypt 的 `$2b$` 格式，cost=12；每次哈希使用随机盐。哈希与校验在线程中执行，不阻塞异步事件循环。
- 设置新密码至少 8 个字符，UTF-8 编码最多 72 字节且不含 NUL；不静默截断、不预哈希后伪装成原 bcrypt。非法新密码返回 VALIDATION_ERROR，校验非法输入或损坏哈希视为凭据不匹配。
- 凭据服务将用户名不存在/密码错误统一为 AUTH_INVALID_CREDENTIALS；不存在用户也执行同成本占位 bcrypt 校验。密码正确后才检查 disabled，返回 ACCOUNT_DISABLED；must_change_password 不阻止验证登录凭据，M1-2 限制后续业务访问。
- 管理员初始化：`python -m app.cli seed-admin --username <name> --display-name <name>`。默认通过终端隐藏输入并确认；`--password-stdin` 从标准输入读取一行，去掉一个末尾换行，保留密码中的空格；不提供密码命令参数或默认管理员密码。
- 开发 Compose 在 API 和 worker 启动前通过 db-init 迁移并检查用户表；仅空表自动创建 admin，随机临时密码保存在开发数据卷 /data/admin.password（0600），首登强制改密。已有账号不改动，生产初始化仍由 deploy/vox 负责。
- username/display_name 为 1–64 个字符且不全为空白，不含控制字符；username 不接受两端空白，不自动大小写转换。
- 种子创建 role=admin、status=active、must_change_password=true；同名活动管理员重复执行返回原 id、created=false，不改密码、显示名或首登标志。同名普通用户或禁用管理员返回 VERSION_CONFLICT，不提权、不启用账号。
- 数据库唯一用户名约束与 ON CONFLICT 保证并发初始化只创建一次；CLI 事务成功提交后才报告创建成功，失败不输出密码、哈希、连接串或原始异常。
- M1-1 的“种子管理员可登录”先通过真实数据库凭据校验服务验收；/api/auth/login 的双 token、限流、审计与首登改密闭环由 M1-2 接通，不增加临时登录接口。


### 4.2 转写 `/api/transcripts`

| 方法/路径 | 说明 |
|---|---|
| POST / | `{file_id, title?, language, diarize, folder_id?}` → 202 `{transcript_id, job_id}`（两段式上传后创建） |
| GET / | 查询：`folder_id`（含子目录，`recursive=true`）、`tag`、`q`、`sort`（created_at\|updated_at\|duration，默认 created_at desc）、分页 |
| GET /{id} | 元信息 + `speakers` + `my_permission`（owner/edit/view）+ `latest_summary`；不含全量段落 |
| PATCH /{id} | `{title?, folder_id?}`（owner 或 edit 成员） |
| DELETE /{id} | 软删（owner） |
| GET /{id}/segments | 分页返回段落（seq 升序） |
| PUT /{id}/segments | 批量编辑（见 4.3） |
| GET /{id}/versions | 版本列表（version_no desc） |
| POST /{id}/versions | 手动快照 |
| GET /{id}/versions/{no} | 版本详情（快照） |
| POST /{id}/versions/{no}/restore | 恢复（生成新版本） |
| POST /{id}/versions/{no}/lock | 锁定 |
| POST /{id}/versions/{no}/unlock | 解锁（生成新版本号） |
| GET/POST /{id}/members | 成员列表 / 添加 `{user_id, permission}` |
| PATCH/DELETE /{id}/members/{user_id} | 改权限 / 移除 |
| PATCH /{id}/speakers/{sid} | `{display_name?, color?}` |
| PUT /{id}/tags | `{tag_ids:[...]}` |

上传校验：扩展名白名单（mp3/wav/m4a/aac/flac/ogg/mp4/mov/mkv/avi）+ ffprobe 可解析出音频流；超限 413；配额不足 413 `STORAGE_QUOTA_EXCEEDED`。

同一 file_id 创建转写时，原子绑定当前 owner 一条未绑定、未释放、未到期的上传引用；没有可用引用返回 409 FILE_REFERENCE_UNAVAILABLE。另建转写须再次 init/complete，去重后不增加原件物理用量。

两段式上传：`POST /api/uploads/init`（filename/size_bytes/sha256/content_type）→ 客户端用预签名 URL 直传 MinIO → `POST /api/uploads/{id}/complete`（校验大小/哈希）→ `POST /api/transcripts {file_id}`；`upload_mode=proxy` 时由 API 流式转存。

#### M1-4 上传 HTTP 实现约定

- POST /api/uploads/init 接收 `{filename, size_bytes, sha256, content_type}`，返回 200 `{upload_id, url, method:"PUT", headers, expires_at}`；字段沿用存储设计 §6.2。size_bytes 为 1..2^63-1 的整数（拒绝布尔值），sha256 为 64 位小写十六进制，filename 为 1..255 字符，content_type 为 1..128 字符且不含控制字符；拒绝额外字段。filename 仅提取白名单扩展名，持久化路径由服务端 UUID 生成。
- PUT /api/uploads/{id}/content 接收原始二进制流，返回 204；proxy 模式 init 返回此地址及 Content-Type。该端点也可供当前 owner 代理写入自己的 pending 上传；必须携带 Bearer，按实际接收字节限制声明大小，不依赖 Content-Length，超出返回 FILE_TOO_LARGE（413）。少传数据在 complete 返回 UPLOAD_INCOMPLETE（409）。
- POST /api/uploads/{id}/complete 返回 200 `{file_id}`。三种操作都复用 CurrentUser：匿名 401、未改密 / 禁用 403；不存在或非当前用户的上传统一 UPLOAD_NOT_FOUND（404），超时 / 已结束的 pending 操作返回 UPLOAD_INCOMPLETE（409）。直传 local / S3 的签名能力 URL 沿用存储鉴权例外。
- init 校验扩展名、max_upload_mb、storage_quota_gb 与磁盘水位；未到期 pending 按声明字节预留配额，用户行锁使并发预留不能超额。字节上限超出为 FILE_TOO_LARGE（413），配额不足为 STORAGE_QUOTA_EXCEEDED（413）。
- complete 从对象存储下载同一份有界快照，先校验字节数 / SHA-256，再对该快照执行 ffprobe，最后从同一快照登记最终 original。格式伪装、没有音频流、探测超时均为 FILE_FORMAT_UNSUPPORTED（415）；大小 / 哈希不符为 UPLOAD_INCOMPLETE（409），均不产生 ready 原件或引用。
- 上传探测只允许 file / pipe 协议和 mp3/wav/mov/aac/flac/ogg/matroska/avi 解复用器，拒绝外部播放列表；探测上限 60 秒，取消时终止子进程。十种白名单扩展名均以真实 ffmpeg / ffprobe 回归。
- file_max_hours 默认 null，不额外限制时长；配置时根据 ffprobe format.duration 校验，超出返回 FILE_TOO_LARGE（413），无法确定有限非负时长返回 415。变更该设置后，尚未成功 complete 的上传按当前时长上限校验。
- complete 沿用 upload_id 引用幂等与同 owner 去重，已成功的 complete 不重新探测、不续期；存储服务接收可选快照校验回调，HTTP 入口始终传入媒体校验。字节存储服务自身仍可用于非 HTTP 测试 / 内部受管对象操作。
- HTTP 层显式提交注册与引用，失败由请求数据库会话回滚；存储异常沿用 STORAGE_BACKEND_UNAVAILABLE（503），可以重试。临时校验文件在成功 / 失败后均删除；没有绕过 BlobStore 写入持久原件。转写创建、任务执行与播放接口仍按 M1-5~8 实现。

播放：`GET /api/transcripts/{id}/audio?kind=playback|original` → 302 预签名 GET（TTL 1h，支持 Range）。

### 4.3 批量编辑（澄清）

单段 PATCH 收敛为**批量原子保存**：前端本地编辑，点保存提交变更集。

```
PUT /api/transcripts/{id}/segments
{ "base_version": 3,
  "changes": [ {"id":"...","text":"...","start_ms":0,"end_ms":1200,"speaker_label":"speaker_1"} ] }
→ 200 { "version_no": 4 }
```

- 服务端先校验 `base_version == current_version`，否则 409 `VERSION_CONFLICT`（前端提示刷新合并）。
- 事务内：将当前状态存快照（version_no=current_version），应用 changes，`current_version += 1`。
- 锁定状态返回 423；view 成员返回 403。

### 4.4 文件夹与标签

- `GET /api/folders` 返回树（嵌套 `children`）；`POST/PATCH/DELETE`，删除非空（含子文件夹或有转写）→ 409 `FOLDER_NOT_EMPTY`。
- `GET/POST/PATCH/DELETE /api/tags`；重名 409。

### 4.5 实时会话 `/api/live-sessions`

- start、rotate-capture-token 可带查询参数 source_type=browser 或 agent。指定时固定来源，已绑定其他来源的轮换请求返回 409，不撤销原令牌。兼容未传参的旧客户端。详情中仅主持人可见 capture_connected（采集连接是否在线，未连接过时可为 null）和 received_ms。Agent 令牌不进 URL、本地存储或观众页。
- 工作台按 q 搜索时，列表项 match_seq 返回首个正文命中段序号，只有标题命中则为 null。GET /api/transcripts/{id}/segments 可传 around_seq，从授权稿件中按实际排序计算目标所在页，优先于 page，仍返回原分页结构。
- 同一接口支持 around_ms（0 至 2147483647 毫秒），定位到该时刻已开始的最后一段所在页；早于首段时返回第一页。参数优先级为 around_seq、around_ms、page。分页结果增加 next_start_ms，即下一页首段起点，末页为 null。播放器仅在开启跟随且越过当前加载范围时请求对应页，避免静音间隔重复请求。
- 稿内查找 POST `/api/transcripts/{id}/matches`，请求体 `{"q":"关键词"}`（1–255 字符）。校验阅读权限后按段序返回命中段数组 `[{"seq":5,"count":2}]`，忽略大小写，按字面量统计不重叠的出现次数。前端按需加载目标页，段内逐处定位，不把正文随命中列表传输。

| 方法/路径 | 说明 |
|---|---|
| POST / | `{title, language, diarize, save_audio, engine_id?, folder_id?}` → 201 会话（status=idle） |
| POST /{id}/start | 仅 host；生成采集令牌 → `{capture_token, ws_url}`；**同时创建 transcript（status=processing，source=live）并回填 transcript_id**，status→live |
| POST /{id}/stop | 仅 host；status→ending，提交 finalize 任务 |
| GET /{id} | 会话信息（观众可访问） |
| GET /{id}/segments?since_seq=&limit=200 | 已确认段落（backlog/断线补拉），观众可访问 |
| POST /{id}/rotate-capture-token | 仅 host；轮换采集令牌（旧令牌立即失效） |

### 4.6 摘要、导出、任务

- 0014 增加可空的 summaries.source_version。历史列表、单条摘要及 latest_summary 返回该字段；成功时保存生成提示词时在稿件读锁内取得的版本，不以排队或完成时的版本替代。原有数据不回填。页面提示来源与当前版本不一致，不自动重新生成。
- 同一用户对同稿、同模板重复发起时，若仍有 queued/running 摘要任务，POST 返回原 job_id（202），不重复派发。模板和历史独立加载，查询失败可重查。
- 任务通过 Jobs.finish 进入 failed 时，同事务写入 job.failed 审计，目标为任务 ID，detail 仅包含 type 和标准 error 码。自动重试中间态不记失败。后台审计按 action=job.failed 筛选。

- 文件转写人工重试：详情 can_retry 仅对原件引用仍有效、最新任务失败或取消的稿件所有者为真。POST /api/jobs/{id}/retry 在所有者锁内复核最新任务和稿件，原件过期返回 410、状态变化返回 409、无权访问返回 404。成功返回 202 {transcript_id, job_id}。保留原稿件和旧任务，按当前默认引擎创建新快照，沿用语言和说话人设置；成功后按新任务计一次用量。审计 transcript.retry 关联前后任务。

- GET /api/me/summary-preference 返回当前用户的 trigger（manual、auto 或 null）与系统 default。PUT 同路径只接受 trigger，传 null 恢复跟随系统。仅影响后续完成的转写，使用 §10.1 已有配置键。
- 转写列表与详情的 active_session_id 仅对本人主持的 live/ending 会话返回 UUID，否则为 null。工作台据此返回主持台。实时会话失败后仅展示已确认段落；audio_saved=false 时不发起播放请求。

- `POST /api/transcripts/{id}/summaries {template_id}` → 202 `{job_id}`；`GET /api/transcripts/{id}/summaries`；`GET /api/summaries/{id}`。
- `GET /api/summary-templates`（全员可读）；管理员 CRUD 在 `/api/admin/summary-templates`。
- `POST /api/transcripts/{id}/export {format: md|txt|docx|pdf, options:{include_timestamps:true, include_speakers:true}}` → 202 `{job_id}`；完成后 `GET /api/jobs/{id}` 返回 `{download_url}`（签名 token，1h 有效）；`GET /api/exports/{token}` 校验签名后 302 到对象存储预签名 URL（1h）。
- `GET /api/jobs/{id}` 通用任务查询；`POST /api/jobs/{id}/cancel`（仅 queued/running 且任务可取消：转写/导出）。

### 4.7 管理后台 `/api/admin`

| 方法/路径 | 说明 |
|---|---|
| GET /users?q=&status=&page= | 列表 |
| POST /users | `{username, display_name, role, initial_password?}`；未提供则生成，响应返回一次性初始密码 |
| PATCH /users/{id} | `{display_name?, role?, status?}`（不能禁用/降级自己） |
| POST /users/{id}/reset-password | 生成临时密码，置 must_change_password |
| GET/POST/PATCH/DELETE /engines | 引擎配置；POST/PATCH 接收 `config`（含密钥，写入即加密）；DELETE 禁止删除默认引擎 |
| POST /engines/{id}/test | 连通性/加载测试 → `{ok, latency_ms, error?}` |
| GET /stats/usage?from=&to=&group_by=user\|engine\|day | 用量聚合 |
| GET /audit-logs?actor_id=&action=&from=&to=&page= | 审计 |
| GET /settings；PATCH /settings | KV 系统设置（按 schema 校验） |
| GET /storage/stats | 按 kind/用户用量、配额、磁盘水位 |

M4-7～9 实现约定：

- 用量与审计的 from/to 为 UTC 日期，包含两端。用量默认按 day，返回 `group_by` 和 `items[{key,name,count,live_count,audio_ms,char_count}]`，按引擎 ID 分组，保留已移除引擎的历史计量。审计另支持精确 username、page_size（1～100），按时间和 id 倒序返回 `items,total,page,page_size`。详情包含操作人、目标、IP、时间与业务预先记录的 detail。
- 存储统计返回 `by_kind`、`recent_additions`（近 7 个 UTC 日新增且仍 ready）、`top_users`（含 username、size_bytes、reserved_bytes）、`quota_bytes` 和 `disk`。对象只计一次，按已用加有效预留排序。
- 设置 GET 返回 §13.2 中已接入的全局值，PATCH 只收非空白名单子集，返回合并结果。留存天数 0～36500，重连宽限 1～300 秒，登录失败限制形如 `5/5min`。审计 `admin.settings.update` 仅记录字段名。v1 并发上限固定，推理服务参数留待 M4-14，不开放写入。鉴权 GET `/api/live-sessions/defaults` 返回 `save_audio,capture_grace_seconds`；创建省略 save_audio 时使用全局默认，显式选择优先。


#### M1-3 用户管理实现约定

- 四个用户端点均要求有效 Bearer、已完成首登改密、当前数据库 role=admin；普通用户返回 FORBIDDEN，未改密返回 MUST_CHANGE_PASSWORD，匿名返回 AUTH_TOKEN_INVALID。用户管理不使用 JWT 中的角色声明。
- GET /users 支持 q（用户名/显示名，不区分大小写的字面子串）、status=active|disabled、page≥1、page_size=1..100（默认 20）；使用通用分页封套，按 created_at 降序、id 升序稳定排序。q 中的 `%`、`_`、反斜杠作为普通字符处理。
- 用户响应白名单为 id、username、display_name、role、status、must_change_password、last_login_at、created_at、updated_at；所有日期 UTC，不返回 password_hash。POST /users 返回 201、上述用户字段及 initial_password，仅本次响应返回密码；未提供或为 null 时由 secrets 生成随机临时密码（24 个 URL 安全字符），指定密码沿用 bcrypt 的 8 字符/72 UTF-8 字节规则。新账号 active 且 must_change_password=true，重复用户名返回 VERSION_CONFLICT（409），不覆盖原账号。
- PATCH /users/{id} 返回更新后的用户字段；只允许 display_name、role、status，至少一个非 null 字段。不能禁用或降级自己（403 FORBIDDEN），可以更新自己的显示名。不允许修改 username、password_hash 或直接清除 must_change_password。创建与修改拒绝额外字段；名称规则沿用 M1-1。
- POST /users/{id}/reset-password 返回 200 `{initial_password}`；生成新临时密码并置 must_change_password=true，保持原 role/status，允许管理员重置自己。PATCH 与 reset 的目标不存在返回 NOT_FOUND（404）。密码不会在后续列表/修改响应中再次出现，管理响应设 Cache-Control: no-store。
- 禁用、实际角色变更、重置密码均在同一事务内吊销目标用户全部 refresh，使既有 access 立即无效；再次启用不恢复旧会话。重置自己的密码后也必须重新登录并改密。
- 管理端点先取得事务级 advisory lock，再校验并锁定当前管理员、锁定目标用户；避免两个管理员按相反顺序操作时死锁。管理员相互禁用/降级时，先成功的一方会吊销对方会话，后续操作重新鉴权失败。
- 创建/修改/重置分别记录 admin.user.create、admin.user.update、admin.user.reset_password，actor 为操作管理员、target 为目标用户；账号变更、会话吊销及审计原子提交，失败全部回滚。审计、日志与错误不含初始密码或哈希。

---

## 5. WebSocket 协议详细

### 5.1 采集端 `/ws/capture/{session_id}`（令牌走子协议）

**连接**：`Sec-WebSocket-Protocol: capture.<token>`，令牌哈希比对 → 会话必须 `live`/`ending` 收尾宽限内；同会话已有活跃采集端且不在 30s 宽限内 → 关闭码 4009 `SESSION_CAPTURE_BUSY`。

**C→S**
- 二进制帧：PCM S16LE / 16kHz / mono，建议 20ms（640B），服务端兼容任意帧长。
- 文本帧：
  - `{"type":"start","source_type":"browser|agent|stream","device_name":"..."}`（首条，必须）
    可选 `sample_rate=16000`、`channels=1`、`format=s16le`；不匹配返回 4011。首条需在 15s 内到达，控制消息最多 4096B，单二进制消息最多 65536B；Uvicorn 传输队列上限 16。
  - `{"type":"pong"}`（心跳回应）
  - `{"type":"stop"}`（请求正常结束，等价于调用 stop 接口）

**S→C**
- `{"type":"state","status":"live|ending|ended","session_id":"..."}`（连接成功后即发）
- `{"type":"seg_partial","seg_id":"u-12","text":"...","start_ms":12000,"end_ms":14800}`
- `{"type":"seg_final","seq":12,"seg_id":"f-12","text":"...","start_ms":12000,"end_ms":17300,"speaker":null}`
- `{"type":"seg_revise","seq":12,"seg_id":"f-12","text":"...","revised":true}`
- `{"type":"error","code":"...","message":"..."}`
- 心跳：服务端 15s 发 `{"type":"ping"}`，客户端 15s 内回 pong，否则断开。
- 心跳超时关闭码 1001，允许在断线宽限内重连；4010 专用于会话不可继续采集。

**关闭码**：4001 令牌无效；4009 采集端冲突；4010 会话已结束；4011 音频参数不支持（采样率≠16k 由采集端负责重采样）。

M2-1～3 实现补充见 reports/m2-capture-design-clarifications.md：创建时固定加密引擎快照；轮换立即撤销旧连接，禁用/强制改密在下个消息或最长 500ms 状态检查撤销。30s 断线宽限内复用 PCM 余量、样本计数和 VAD 循环状态，客户端只补发尚未发送的音频（协议无偏移字段，不做重复音频去重）。超时 failed，确认段落保留。stop 提交后不再接收音频，现有采集状态保留 30s，只有已有采集状态可重连；迟到音频不推进计数。

### 5.2 观众端 `/ws/live/{session_id}?since_seq=<int>`（令牌走子协议）

**连接**：`Sec-WebSocket-Protocol: bearer.<base64url(jwt)>`，JWT 校验（任意登录用户）；会话须 `live/ending/ended`。

**S→C 顺序**：
1. `{"type":"session_state","session_id":"...","title":"...","status":"live","language":"zh","diarize":false,"started_at":"..."}`
2. `{"type":"backlog","segments":[...],"has_more":false}`（按 since_seq 之后、seq 升序，单批 ≤500）
3. 实时事件流：`seg_partial` / `seg_final` / `seg_revise` / `session_ended {transcript_id}`
4. 心跳同上。

**C→S**：`{"type":"pong"}`；无其他控制消息（观众端只读，暂停/回溯纯客户端行为）。

**幂等**：客户端以 `seg_id` 覆盖 partial、以 `seq` 去重 final/revise；重连携带 `since_seq=已收到的最大 seq`。

M2-6：网关先确认 Redis 订阅，再读取 DB；对外顺序仍为状态、按页 backlog、实时事件。backlog 的段落字段同 HTTP 段落接口，服务器连续发送至 has_more=false；重复 final 按 seq 过滤，已有 seq 的 revise 仍可覆盖。最新临时稿仅缓存在 Redis 600s，确认稿提交后删除。已结束会话回放 backlog 后发 session_ended；进行中会话失败后发带 failed=true 的终止事件。每次心跳复查 JWT、登录会话及账号状态。4401 未登录/凭据失效，4400 游标或路径不合法，4403 违反只读约束，4010 会话不可加入，1013 队列过载或订阅中断需补拉。游标只覆盖新增 seq，离线期间已知段落的修正需重读对应区间。

### 5.3 事件时序示意

```
采集端 ──PCM 20ms──▶ 服务端 ring buffer
                        │ 每 2s: partial ──▶ 广播
                        │ VAD 静音: final ──▶ 入库 + 广播
                        │ final 后: revise（最近2段合并）──▶ 广播
观众端 ◀── session_state + backlog + 事件流
```

---

## 6. 实时识别管线详设

### 6.1 参数表

| 参数 | 默认 | 说明 |
|---|---|---|
| SAMPLE_RATE | 16000 Hz | 强制 |
| FRAME_MS | 20ms | 采集帧 |
| VAD_WINDOW | 512 samples | Silero 输入 |
| VAD_SPEECH_THRESHOLD | 0.5 | 语音概率阈值 |
| CUT_SILENCE_MS | 500ms | 连续静音达到即切分 |
| MIN_SEGMENT_MS | 1000ms | 累计有效语音不足不做静音切分（按 U-LIVE-03，避免碎句） |
| MAX_SEGMENT_MS | 12000ms | 强制切分上限 |
| PARTIAL_INTERVAL_MS | 2000ms | partial 节流 |
| PARTIAL_MAX_INFLIGHT | 1 | 同时进行的 partial 任务数 |
| FINAL_QUEUE_MAX | 8 | 等待识别的已切分语句上限，超出转 failed，避免长时间积压时静默丢句 |
| REVISE_WINDOW_MS | 25000ms | 回填最多合并最近 2 段 final 的音频 |
| REVISE_SIMILARITY | 0.95 | difflib ratio 低于此值才发 revise |
| REVISE_MAX_PER_SEG | 1 | 每段最多回填一次 |
| CONTEXT_FINALS | 2 | final 识别时拼入的上一段文本数 |
| RING_BUFFER_SECONDS | 30 | 回填所需音频保留 |
| STRATEGY | `fixed_window` | 流式策略：`fixed_window` / `local_agreement` |
| AGREEMENT_DECODE_INTERVAL | 1000ms | LocalAgreement 解码间隔 |
| AGREEMENT_MIN_COMMIT | 2 词 | 稳定前缀最小确认长度 |
| AGREEMENT_BUFFER_MAX | 15000ms | 未确认缓冲上限，超过强制收尾 |

Silero 使用 faster-whisper 1.2.1 自带 v6 ONNX，CPU 推理在线程执行，按会话保存 h/c 和 64 样本上下文，不联网下载或降级为能量检测。20ms PCM 流重新拼为 512 样本窗口，阈值 `>=0.5`；静音达到 500ms 的量化误差最多 32ms，12s 为精确硬上限。纯静音不产生识别段且不积累段落音频；前导静音不纳入段落。30s ring、最长 12s 当前段和一份最近切分均有界。flush 的检测补零不计入实际音频或时间戳，实际尾段识别与归档由 M2-7 接通。

### 6.2 主循环伪代码（策略 A：固定窗口 + 回填）

```python
# 每收到一帧 PCM：
buffer.append(frame)
segment_buf.append(frame)
speech = silero.predict(frame) >= 0.5   # 实现先拼为 512 样本窗口
speech_ms += FRAME_MS if speech else 0
silence_ms = 0 if speech else silence_ms + FRAME_MS

if speech_ms >= MIN_SEGMENT_MS and silence_ms >= CUT_SILENCE_MS:
    await cut_final(forced=False)
elif segment_ms(segment_buf) >= MAX_SEGMENT_MS:
    await cut_final(forced=True)
elif segment_ms(segment_buf) >= PARTIAL_INTERVAL_MS and now - last_partial >= PARTIAL_INTERVAL_MS:
    if partial_inflight < PARTIAL_MAX_INFLIGHT:
        schedule_partial(segment_buf.snapshot())   # 不阻塞主循环

async def cut_final(forced):
    audio = segment_buf.take()
    prompt = "。".join(last_finals_text[-CONTEXT_FINALS:])
    result = await asr.transcribe(audio, language=LANG, context_prompt=prompt or None)
    seq += 1
    seg = insert_segment(seq, result.text, ts_of(audio), revised=False)
    publish({"type":"seg_final", "seq":seq, "seg_id":f"f-{seq}", ...})
    if not forced:
        schedule_revise(seq)   # 合并最近 2 段重识别
    last_finals_text.append(result.text)

async def revise(seq):
    if segs[seq].revised: return
    audio = ring.audio_between(segs[seq-1].start if exists else segs[seq].start, segs[seq].end)
    prompt = "。".join(text of finals before seg-1)
    new_text = await asr.transcribe(audio, prompt=prompt)
    if ratio(segs[seq].text, new_text) < REVISE_SIMILARITY:
        update_seg(seq, text=new_text, revised=True)
        publish({"type":"seg_revise","seq":seq,"seg_id":f"f-{seq}","text":new_text,"revised":True})
```

M2-4～5 实现说明：每个会话复用一个识别器，解码与 WS 接收分离。以当前段的样本区间生成累计临时稿，按单调时钟节流；切分后迟到的临时识别结果丢弃。确认稿按序解码，用最近两条已提交的文本作为上下文，空结果不占 seq。先提交再通知 Redis 和采集端。

非强制切分后串行执行一次回填，读取 ring 中最近两段的完整区间，超过 25s 或已淘汰则跳过。合并结果按 ASR 相对时间戳映射回各自的原段，跨两句且无法可靠拆分时保留原稿；不把合并全文写入最后一段。仅在相似度严格低于 0.95 且数据库原文未变、revised=false 时更新，保持 seq 和时间戳不变，同一段最多成功修正一次。

### 6.3 流式策略 B：LocalAgreement（可插拔）

与策略 A 共用事件协议：`partial` / `final` 均携带该句**累计**文本，前端按 `seg_id` 覆盖；`seq` 在句子开始时分配。

```python
buf = []                     # 未确认音频
committed = []               # 已确认词
last_hyp_words = []

每 AGREEMENT_DECODE_INTERVAL（1s）解码 buf：
    hyp = asr.transcribe(buf, prompt=previous_final_text)
    agree = longest_common_prefix_words(hyp, last_hyp_words)   # 单词级公共前缀
    new_words = agree[len(committed):]
    if len(new_words) >= AGREEMENT_MIN_COMMIT:
        committed += new_words
        buf = trim_audio_by_words(buf, hyp, keep_from=len(committed))   # 按词时间戳/比例裁剪
        publish_final(seq, "".join(committed))
    else:
        publish_partial(seq, "".join(hyp))
    last_hyp_words = hyp

静音 ≥ CUT_SILENCE_MS 或 buffer_ms ≥ AGREEMENT_BUFFER_MAX：
    publish_final(seq, "".join(last_hyp_words))   # 收尾，零丢字
    seq += 1
```

要点：
- 已确认音频从缓冲裁剪（有词时间戳用词边界，无则按字符比例估算），降低重复解码成本。
- 句尾仍执行与策略 A 相同的边界 `revise`（合并上一句重识别一次）。
- 策略选择：迁移 0008 仅在缺失时写入 `system_settings.streaming_strategy` 默认 JSON 字符串 `fixed_window`。首次采集握手读取系统配置，断线重连不重选，`local_agreement` 为可选原型。实测见 reports/strategy-comparison.md。

### 6.4 会话状态机

```
idle ──start──▶ live ──stop/采集端 stop──▶ ending ──finalize 完成──▶ ended
live/ending ──异常(管线崩溃/最终化失败)──▶ failed（保留已确认段落）
idle ──start 重复──▶ 409 SESSION_STATE_INVALID
```

- `start` 时事务内：创建 transcript（processing）→ 生成令牌哈希 → status=live → 建 Redis state。
- `ending` 期间：拒绝新的 `start`，依 §17.4 在 stop 时冻结接收；采集端应在发送 stop 前排空尾帧。等待已接收的识别任务（上限 30s）→ flush 尾段 → 可选录音转码归档 → 统计 duration/char_count → status=ended。30s 断线续传仅适用于 stop 前。
- 明文采集令牌仅返回一次；轮换后旧哈希失效。

### 6.5 Redis 键

| 键/通道 | 类型 | 用途 |
|---|---|---|
| `live:events:{sid}` | Pub/Sub | 事件广播 |
| `live:partial:{sid}` | String(JSON), TTL 10m | 最新 partial（迟到观众首帧） |
| `live:state:{sid}` | Hash, TTL 12h | 状态缓存（status/started_at） |
| `celery:queue:live` | List | 实时收尾任务队列（高优先级） |

### 6.6 说话人（实时）

v1 实时阶段不做在线聚类：若 `diarize=true` 且 `save_audio=true`，finalize 时对 WAV 跑 pyannote，回填段落的 speaker_id（不广播，观众在会话结束后按权限查看）。`save_audio=false` 时忽略 diarize 并记录审计说明。

---

## 7. 采集层详设

### 7.1 浏览器采集（M2）

- `enumerateDevices()` → audioinput 列表；默认 `default`；设备名展示（无权限时显示「未知设备」）。
- `AudioContext({sampleRate: 16000})`（不支持时回退 48k + 重采样）；`AudioWorklet` 每 320 samples（20ms）postMessage。
- 重采样：线性插值（语音够用）；降混：多声道取均值。
- 断线：WS 关闭 → 指数退避重连（1s→30s），令牌复用（30s 宽限内），超过宽限提示「会话已断开，请重新开始」。
- 页面可见性：`visibilitychange` 隐藏时提示保持前台；`screen.wakeLock` 申请防休眠。
- 必须 HTTPS（`localhost` 例外）；部署文档写明启用 `https + wss`。

### 7.2 本地采集 Agent（M4）

M4-10/11：分离能力独立于 ASR，启用并保留录音时检查模型配置，缺配置返回 503。收尾复用私有 WAV，分离推理失败写 live.diarization_failed，文字与录音继续归档。API 与 worker 均需用 WITH_PYANNOTE=1 构建并挂载模型。

Agent 使用 FFmpeg 输入（ALSA / DirectShow），100ms 一包，子协议 pcm.v1 和 capture.{token}。重连仅补发最近 2 秒未发送数据；--grace 默认 30 秒，可与管理员配置同步。使用见 agent/README.md。

- 独立目录 `agent/`：Python 3.11 + `sounddevice`（WASAPI/ALSA）或 ffmpeg 子进程式采集。
- 配置：服务器地址、会话 ID、采集令牌（命令行或配置文件）；`agent --list-devices`、`agent --session <id> --device <n>`。
- 与浏览器共用 WS 协议；`source_type=agent`；本地缓冲 2s，断线重连补发（超 30s 丢弃并告警）。
- 安装包形态：提供 `run_agent.bat`/`run_agent.sh` + 依赖锁文件；后续可打 PyInstaller 单文件。

### 7.3 网络音频流拉取（M5，可选）

- 后台配置流地址（RTSP/SRT）与采样参数；`ffmpeg -i <url> -f s16le -ar 16000 -ac 1 -` 输出管道 → 注入 ingest。
- 断流自动重连（退避 5s），状态上报会话面板。
- 管理员 GET/PUT/DELETE `/api/admin/settings/audio-source`；PUT 传 `url`、可空 `channel`（1–8，不指定则混为单声道），加密保存；GET 仅返回 configured、protocol、channel。RTSP 走 TCP，SRT 输入为 MPEG-TS；读取 15 秒超时按断流处理。仅配置受信设备，部署侧限制服务出网及进程参数访问权限，URL 可能含设备凭据。
- 管理员 POST `/api/admin/settings/audio-source/test`，只探测已保存的配置，未配置返回 409。记录审计后读取首个 100 ms 音频块并关闭拉流。成功返回 `{ok:true,silent:boolean}`，silent 仅表示本次采样全零；失败返回 `{ok:false,issue}`，issue 为 timeout、unavailable 或 no_audio，不回显设备地址、凭据和底层异常。
- 主持人会话详情的 stream_issue 可为空，重连时提示上述原因或 disconnected（收音后断流），恢复接收后清除。
- 管理员主持人 POST `/api/live-sessions/{sid}/start-stream`，返回 LiveInfo，source_type=stream，不签发采集令牌且禁止轮换；GET 会话详情向主持人返回 stream_status（connecting/receiving/reconnecting）和 received_ms（服务端累计样本时钟）。使用已有 stop 收尾。配置变更对后续启动生效。

### 7.4 实时引擎与投屏（M5）

- 登录后 GET `/api/live-sessions/engines` 返回启用 ASR 的 id、name、provider、is_default、cantonese。创建会话可指定 engine_id 和 hotwords（最多 16 个，每个 1–32 字符），仅随会话加密快照保存。Whisper 支持 large-v3、large-v3-turbo 选择 language=yue；本地与独立推理均按请求传 hotwords，独立推理使用 X-ASR-Options.hotwords，不改变模型缓存键。
- 后台新增 ASR provider=funasr，config.base_url 为无凭据 ws/wss 地址，可配置 hotwords 词权重表；限定实时会话，不能设为文件默认。服务端部署模型决定语言能力。使用 [FunASR WebSocket 协议](https://github.com/modelscope/FunASR/blob/main/runtime/docs/websocket_protocol.md) 的 offline 请求逐窗解码 16k PCM，热词按 JSON 字符串发送，会话词默认权重 20，已有配置优先。预览与确认由 M2 调度，不是原生 2pass 流式解码。只连接可信内网服务。
- 观众页可切换大屏布局，投屏字号独立，沿用原鉴权和字幕事件；浏览器不支持全屏时使用视口布局。

---

## 8. 文件转写管线详设

1. 上传：两段式入 MinIO（前缀 `uploads/{yyyy}/{mm}/{uuid}/original.<ext>`），`files` 登记 `upload_original`（`expires_at=原件留存天数`，默认 30 天）；超出 settings 上限 → 413；扩展名白名单 + ffprobe 校验 → 415；配额校验 → 413。
2. ffmpeg 归一化：临时下载副本 → `-vn -ac 1 -ar 16000 -c:a pcm_s16le` 中间 WAV（识别用，不入对象存储、完成后删除）；失败 → job failed（`MEDIA_DECODE_FAILED` 记 error 字段）。
3. ASR：faster-whisper 内置 VAD 分块（30s 窗口），`beam_size=5`，`language` 显式传入；进度 = 已处理时长/总时长。
4. 可选分离：pyannote → 说话人区间；按交叠比例（>50%）绑定到段落，生成 speakers。
5. 转码播放音频：`-vn -ac 1 -c:a aac -b:a 48k -movflags +faststart` → `playback.m4a` 入 `playback/` 前缀，登记 `files(kind=playback_audio)`（默认 90 天）；播放器只读这一份。
6. 入库：segments 批量写（每 100 段一批），更新 duration/char_count，status=done；写 usage_records。
7. 自动摘要（settings `summary_trigger=auto`）：入队 summarize，模板取默认（内置「会议纪要」）；失败不影响转写状态，摘要单独置 failed。

重试策略：归一化解码失败直接 failed（与总体设计 §8.4 一致）；可恢复的任务执行异常重试 1 次（Celery `autoretry_for` + backoff 60s）；仍失败置 failed 并记录 error。

### 8.1 M1-5 归一化与任务框架实施约定

- 迁移 0004 建立 §2 的 jobs 表，状态为 queued / running / done / failed / canceled，progress 为 0..100；数据库是任务查询的事实源，不把 Celery result backend 作为业务状态。创建任务的业务方须先提交资源与 job，再发布消息；消息只传 job_id，task_id 使用 job_id。
- Celery 5.6.3 + Kombu 5.6.2，沿用 redis-py 5.3.1 和 Redis 7.2。声明 default / gpu / live 队列，文件任务路由 gpu，实时收尾路由 live，Redis key 前缀 celery:queue:；开发 worker 按 live,gpu,default 消费，单进程并发 1、prefetch=1。只接受 JSON，关闭 Celery 结果存储，开启 late ack / worker-lost redelivery，UTC 运行。
- `register_job_task` 提供处理器注册接口，调用 `run_job` 管理状态；默认自动重试一次、退避 60 秒且不随机抖动。任务处理器在 M1-7 等对应业务任务注册，M1-5 不增加虚假的完整转写处理器。测试用真实 Redis worker 注册隔离的验收处理器；生产默认退避参数另外核对，测试仅将等待缩短为 1 秒。
- 执行器用 PostgreSQL 会话级 advisory lock 防止同一 job 同时执行；锁连接生命周期独立于状态更新事务，避免运行期间长时间持有 jobs 行锁。worker 崩溃时连接关闭释放锁，running 可由重新投递的任务接管；done / failed / canceled 和被另一个执行器持锁的任务不会再次运行。
- 执行器将任务置 running，转写置 processing，记录首次 started_at 与每次执行的 worker 标识；进度只在当前执行中单调增加至 99。成功后 job done / progress=100、转写 done；重试期间 job / 转写 queued，最终异常 job / 转写 failed。error 只保存公开错误码，未知异常为 INTERNAL_ERROR，不保存原始异常、正文或凭据。
- GET /api/jobs/{id} 返回 `{id,type,ref_id,status,progress,error,priority,started_at,finished_at,created_at,updated_at}`，不返回内部 worker 标识。M1-5 只开放 transcribe 的当前 owner 且未删除转写的任务；其他类型按后续资源权限映射接入前统一 404。匿名 401、未改密 / 禁用 403、他人 / 不存在 / 已删除资源对应任务 404。
- POST /api/jobs/{id}/cancel 返回 200 与相同任务字段；仅 queued / running 可取消，终态返回 VERSION_CONFLICT（409）。job 置 canceled / finished_at；取消转写时稿件置 failed，取消导出不改变稿件。执行器每秒检查状态并协作取消处理器，阻止后续进度或成功结果覆盖取消状态。
- `normalized_original` 只读取当前 owner、有效且未释放的转写上传引用与 ready 原件，复用 BlobStore 下载临时副本并核对字节 / 哈希，再归一化为 mono / 16kHz / pcm_s16le。无有效引用 / 对象为 FILE_EXPIRED，损坏或解码失败为 MEDIA_DECODE_FAILED（任务 error，非新 HTTP 错误码）。暂时存储不可达保留 STORAGE_BACKEND_UNAVAILABLE，按一次重试处理。
- 原件下载副本在成功 / 失败后删除；识别 WAV 不注册、不写回对象存储，处理器成功后即删，失败 / 取消按既有 .failed 标记保留 24h。进入归一化上下文之后的 ASR 异常保留其原错误，不误报为解码失败。M1-7 必须继续遵循 §17.7，在重试识别写入前清理原有 segments / speakers。
- Compose 新增使用同一存储卷 / Redis / 数据库的 worker 与定向 ping 健康检查；不在本任务启动 beat 或留存调度，M4-9 接入。


---

### 8.2 M1-6 ASR 适配层实施约定

- `services/asr/base.py` 定义 ASREngine、Capability、AudioRef、ASRSegment 与 TranscriptResult。输入为 `AudioRef(path)`，只接收内部归一化后的 mono / 16kHz / PCM s16le WAV 临时路径，不能传入 URL 或对象键；业务调用前须经过 `normalized_original` 的注册表 / 引用校验。
- `transcribe(audio, *, language, diarize=false, context_prompt=null)` 异步返回 `{language,duration_ms,segments:[{start_ms,end_ms,text,speaker_label,confidence}]}`；text 属性按段落顺序拼接。时间戳为相对输入的整数毫秒，0≤start<end≤duration，段落起点有序；结果和配置不可变。空识别结果允许 segments 为空，不虚构段落。
- M1-6 两种引擎仅声明 timestamps / languages，不声明 streaming、diarization、hotwords 或 word_timestamps。原生 stream_session 调用返回 ENGINE_UNAVAILABLE；M2 用 transcribe 分块模拟流式。diarize=true 返回 VALIDATION_ERROR；真正分离由 M4-1 的独立管线实现。
- language 必须显式指定，不接受空值 / auto / 两端空白；faster-whisper 根据模型 supported_languages 再检查，未知语言返回 VALIDATION_ERROR。不自动检测短句语言，不将模型不支持的选项静默忽略。
- `mock_asr` 为显式注册的测试引擎；按 PCM 内容识别，绝不按文件名返回文本。每 1000ms 一块，全零块无段落；非零块默认返回「今天讨论转写系统。」，块首 S16LE 样本为 2000 时返回「This is a test.」。delay_seconds（0..60，默认 0）模拟异步延迟；force_revise（默认 false）且带 context_prompt 时返回固定修正文本。测试 PCM 生成器放在 tests/utils/pcm.py。
- `faster_whisper` 使用 1.2.1，首次调用才在线程中加载模型；复用当前适配器实例的模型。config 为 `{model:"large-v3",compute_type:null,cpu_threads:4}`，拒绝额外字段，model 只能为不含路径分隔符的本地目录名。模型目录为 `WHISPER_MODEL_DIR/model`；ASR_DEVICE 默认 cpu（int8），cuda 默认 float16，可显式指定 int8 / float16 / float32 / int8_float16。
- 模型包须包含 model.bin、config.json、tokenizer.json 与 vocabulary.txt 或 vocabulary.json；缺文件立即 ENGINE_UNAVAILABLE。加载使用 local_files_only=true，不触发上游缺 tokenizer 时的联网回退；不自动下载权重、不静默换模型或切换 mock。显式离线准备说明见 backend/README.md。
- 推理显式传 language、initial_prompt、beam_size=5、vad_filter=true、chunk_length=30、word_timestamps=false；遍历上游惰性 segments 也在线程中完成。起止秒转整数毫秒，边界裁剪到输入时长，忽略空文本 / 零长段；confidence=exp(avg_logprob) 并封顶 1，仅为模型分数参考，不是校准概率。非法非有限输出或加载 / 推理异常统一 ENGINE_UNAVAILABLE，不返回原始异常与路径。
- 进程内推理锁覆盖模型加载和解码，避免多个调用同时推理。取消设置停止标记，等待当前原生调用退出、在下一个段落边界停止，再释放输入文件与锁；不会在后台线程仍读 WAV 时提前删除文件。单次原生调用无法硬中断，M2 跨网关 / worker 的资源仲裁与 M4 独立推理服务仍按 §17 / §10.3 实现。
- `registry.build_engine(provider,config,settings)` 从显式配置快照构造适配器；未知 provider 返回 ENGINE_UNAVAILABLE、非法配置返回 VALIDATION_ERROR。M1-6 不增加引擎配置表 / CRUD / 默认引擎兜底；DB 加密配置、缓存失效和热切换随 M4-6 接入。
- Compose 将独立 whisper_models 卷只读挂载至 /models；API / worker 启动不会加载模型或占用显存。模型、原始音频和测试产物只存本地忽略目录 / 卷，不进 Git / Docker build context。真实模型手动冒烟脚本为 tests/manual/asr_smoke.py，CI 只跑确定性 mock 与适配器契约。
- M1-6 的 mock 链路覆盖受管原件→归一化→ASR→job 完成和临时 WAV 清理；业务上传后创建 transcript、生产转写处理器、段落 / 用量入库及进度计算随 M1-7 接入，不用测试处理器冒充完整产品出稿。

## 9. 版本、编辑与锁定详设

- 快照生成时机：批量保存前、手动快照、恢复、解锁、锁定。
- 版本号：`transcript.current_version` 单调递增；快照里保存的是**变更前**状态，version_no=变更前 current_version。
- 锁定语义：锁定记录在最新版本的 `locked=true`；`current_version` 对应版本锁定时，后续编辑一律 423；解锁 = 新增版本（内容不变）+ 解锁标记，允许编辑。
- 并发：批量编辑以 `base_version` 做乐观锁；两个编辑者同时保存，后者 409。
- 手动快照 POST /versions、历史恢复 POST /versions/{no}/restore、说话人更新 PATCH /speakers/{sid} 支持正整数查询参数 `base_version`。工作台发送当前工作副本版本号，恢复路径中的 no 仍为历史来源。后端在稿件行锁内校验基线，过期返回 409 VERSION_CONFLICT，不新增快照。兼容未传基线的旧调用，其行为保持不变。
- 编辑期间遇到权限变更或锁定导致的保存失败时保留页面内草稿，暂停提交。加载最新稿时重新检查权限和锁定状态，按段序及字段合并；采用最新稿只替换冲突字段，其余本地修改继续保留。
- 恢复历史版本：以快照内容替换工作副本（重新分配 speaker 映射），生成新版本，不删除历史。

---

## 10. 摘要与导出详设

### 10.1 摘要

- 模板渲染：Jinja2 变量 `{{transcript}}`（段落拼装：`[mm:ss] 说话人: 文本`）、`{{title}}`、`{{language}}`；prompt 上限 64k 字符，超出截断并记录。
- 触发策略解析：用户级设置（`system_settings.user_summary_override:<uid>`，可空）> 全局 `summary_trigger`；`manual|auto`。
- 适配器：OpenAI 兼容（`base_url/model/api_key`）与 Ollama（`base_url/model`）；`temperature=0.3`，`max_tokens=4096`。
- 输出两种模式（模板 `output_mode`）：
  - `md`：自然语言 Markdown 纪要（默认）；
  - `structured`：JSON `{summary_md, todos:[{task, assignee, due}], decisions:[], people:[], keywords:[]}`，用 `jsonschema` 校验，失败重试 1 次后置 failed；`summaries.structured` 存 JSONB，`content_md` 存 `summary_md`。
- 前端渲染 + 复制；记录 tokens 用量。

### 10.2 导出

- 渲染器：md/txt（纯拼接）、docx（python-docx：标题、元信息表、段落列表）、pdf（Jinja2 HTML → weasyprint）。
- 文件名：`{sanitized_title}_{yyyymmdd}.{ext}`；sanitize 仅保留中英文数字与 `-_`。
- 下载令牌：JWT `{sub: job_id, exp: +1h}` 签名；刷新页面需重新生成链接（幂等：同一 job 重发布同 token 直到过期）。
- 导出产物入对象存储 `exports/{job_id}/` 并登记 `files(kind=export, expires_at=7 天)`；下载经签名 token 302 到预签名 URL。

### 10.3 ASR 推理服务（M4）

实现：ASR_SERVICE_URL 为空时使用本地适配器；生产默认 http://asr_service:8100。地址和令牌由部署环境限定。除健康检查，内部请求均需 Authorization: Bearer，模型目录只读。GET /v1/models 返回 models 和 loaded；POST /v1/load 接受 FasterWhisperConfig。POST /v1/transcribe 的 body 是归一化 WAV，X-ASR-Options 是 ASCII 转义的 JSON，包含 config、language、可选 prompt 和 strategy，响应含 text、language、duration_ms、segments。WS 首条同 options，随后发 s16le 16kHz 单声道二进制，单窗口最长 30 秒，结束发 {"type":"stop"}，响应 type 为 partial 或 final。实时网关继续按既有策略分段后经 HTTP 解码。MODEL_IDLE_UNLOAD_MINUTES 默认 15。

M4-15：模板 output_mode 支持 md 和 structured。0013 新增 summaries.output_mode，入队时与 template_snapshot 同时冻结，旧记录默认 md。摘要详情、历史和稿件最新摘要返回 output_mode 和 structured（Markdown 时为 null）。结构化 JSON 五个字段均必填；todos 项含非空 task、可空 assignee 和 due，其他列表为非空字符串数组。非法输出重试一次，仍非法失败，不写入非法内容。

- 独立容器 `asr_service`（FastAPI + 模型运行时），独占 GPU；backend 通过内部令牌调用。
- 接口：
  - `GET /healthz`、`GET /v1/models`（可用模型与加载状态）
  - `POST /v1/transcribe`（音频字节 + language + prompt + strategy）→ `{text, segments?, timestamps?}`
  - `WS /v1/stream`（PCM 帧输入，输出 partial/final 事件；参数同上）
  - `POST /v1/load`（backend 下发引擎配置）
- 模型管理：单模型驻留（LRU），空闲 `model_idle_unload_minutes` 后卸载；加载失败返回明确错误码。
- 失败语义：服务不可达/加载失败 → 适配层抛 `ENGINE_UNAVAILABLE`，任务 failed 可重试；本地进程内适配器保留用于开发与测试。

---

## 11. 权限矩阵

| 能力 | owner | edit 成员 | view 成员 | 其他登录用户 | admin |
|---|---|---|---|---|---|
| 查看详情/段落/版本列表 | ✅ | ✅ | ✅ | ❌ | ❌（仅审计） |
| 播放音频 | ✅ | ✅ | ✅ | ❌ | ❌ |
| 批量编辑段落 | ✅ | ✅ | ❌ | ❌ | ❌ |
| 锁定/解锁/恢复版本 | ✅ | ✅ | ❌ | ❌ | ❌ |
| 管理成员 | ✅ | ❌ | ❌ | ❌ | ❌ |
| 改标题/文件夹 | ✅ | ✅ | ❌ | ❌ | ❌ |
| 删除（软删） | ✅ | ❌ | ❌ | ❌ | ❌ |
| 生成摘要/导出 | ✅ | ✅ | ✅ | ❌ | ❌ |
| 加入实时会话（观众） | — | — | — | ✅（任意登录） | ✅ |
| 开始/结束会话 | ✅（host） | — | — | — | — |
| 管理用户/引擎/设置 | — | — | — | — | ✅ |

管理员默认**不可**直接读取他人转写内容（隐私原则），仅可见审计元数据。

---

## 12. 前端详设

### 12.1 路由

| 路径 | 视图 | 守卫 |
|---|---|---|
| /login | LoginView | 未登录 |
| / | WorkbenchView | 登录；must_change_password → /change-password |
| /change-password | ChangePasswordView | 登录 |
| /transcripts/:id | TranscriptView | 登录 + 资源权限（API 判定） |
| /live/new | LiveCreateView | 登录 |
| /live/:id | LiveHostView | host |
| /live/:id/view | LiveViewerView（响应式，平板/手机） | 登录 |
| /settings | SettingsView | 登录 |
| /admin/* | admin 视图组 | admin |

### 12.2 关键交互

- **播放器同步**：`timeupdate` → 高亮 `start_ms <= t < end_ms` 的段落；点击段落 → `currentTime = start_ms/1000`；编辑时间戳后即时重算高亮。
- **段落编辑**：本地编辑态，脏标记；保存 → `PUT /segments`（带 base_version）；409 时提示「内容已被更新」并提供「加载最新」。
- **观众端跟随**：`follow` ref 控制；用户向上滚动或点「暂停跟随」→ follow=false（仅本地）；「回到底部」→ 恢复。视频字号/主题 localStorage。
- **WS 客户端**：单例封装，指数退避 1s→30s（带 jitter）；重连带 `since_seq`；心跳 15s；页面隐藏不主动断开。
- **上传**：`POST /uploads/init` → 预签名 PUT（XHR 进度条，直传 MinIO）→ `complete` → 创建转写；完成后跳详情页轮询 job（2s 间隔，失败停止并提示）。`proxy` 模式下走 API 流式上传。
- **移动端兼容（观众页）**：移动优先布局（320–1366px），`dvh` 与 `safe-area`，触控目标 ≥44px；常亮三级降级（Wake Lock → 静音视频 → 提示）；切后台回前台按 `since_seq` 重连补拉；长会话 DOM 保留最近 500 段、历史按需加载；二维码入场。

### 12.3 状态管理

- `authStore`：tokens（localStorage）+ user；401 拦截 → 自动刷新一次 → 失败跳登录。
- `transcriptStore`：当前详情、段落、版本、成员、摘要；按资源 id 缓存。
- `liveStore`：会话元信息、实时段落（Map<seg_id, seg>）、连接状态。

---

## 13. 配置项清单

### 13.1 环境变量（backend/.env）

| 变量 | 说明 |
|---|---|
| APP_ENV | dev / prod |
| SECRET_KEY | JWT 签名密钥（≥32 字节随机） |
| FERNET_KEY | 引擎配置加密主密钥 |
| DATABASE_URL | postgresql+asyncpg://... |
| REDIS_URL | redis://... |
| STORAGE_BACKEND | local / s3（生产默认 s3） |
| STORAGE_DIR | 本地驱动根目录与临时目录（默认 /data） |
| S3_ENDPOINT | MinIO 地址（如 http://minio:9000） |
| S3_PUBLIC_ENDPOINT | 浏览器可达的 S3 origin；内部 S3_ENDPOINT 供服务调用，不在签名后替换域名 |
| STORAGE_CAPACITY_DIR | 可选的 S3 数据盘只读挂载路径；未配置则磁盘容量返回未知，禁止用 API 临时盘冒充 S3 容量 |
| S3_BUCKET | 默认 voxnote |
| S3_ACCESS_KEY / S3_SECRET_KEY | 对象存储凭据 |
| PRESIGN_PUT_TTL_SECONDS | 默认 900 |
| PRESIGN_GET_TTL_SECONDS | 默认 3600 |
| PUBLIC_BASE_URL | 对外地址（生成下载链接/WS URL） |
| ACCESS_TOKEN_TTL_MINUTES | 默认 15 |
| REFRESH_TOKEN_TTL_DAYS | 默认 7 |
| LOG_LEVEL | INFO |
| ASR_DEVICE | cuda / cpu |
| WHISPER_MODEL_DIR | 模型缓存目录 |

### 13.2 系统设置（system_settings，后台可改）

| key | 默认 | 说明 |
|---|---|---|
| summary_trigger | "manual" | manual / auto |
| file_max_hours | null | 单文件时长上限（null=不限） |
| storage_quota_gb | 10 | 每用户存储配额（GB） |
| original_retention_days | 30 | 上传原件留存天数 |
| playback_retention_days | 90 | 播放音频留存天数（含 live_recording） |
| max_upload_mb | 2048 | 单次上传上限（MiB）；同时受用户配额约束 |
| upload_mode | "direct" | direct（预签名直传）/ proxy（API 转存） |
| export_retention_days | 7 | 导出产物保留天数 |
| live_default_save_audio | true | 实时会话默认是否留存音频 |
| login_rate_limit | "5/5min" | 登录失败限流 |
| capture_grace_seconds | 30 | 采集端重连宽限 |
| max_concurrent_live | 1 | 同时活跃的实时会话上限（v1，见 §17.2） |
| streaming_strategy | "fixed_window" | fixed_window / local_agreement（M2 对比后定默认） |
| asr_service_url | null | M4 起独立推理服务地址（null=进程内适配器） |
| model_idle_unload_minutes | 15 | 推理服务模型空闲卸载 |

---

## 14. 存储布局与清理

生产：MinIO 单桶 `voxnote`，按前缀划分；本地驱动（开发/降级）在 `STORAGE_DIR` 下同构：

```
voxnote/（或 STORAGE_DIR/）
├── uploads/{yyyy}/{mm}/{uuid}/original.<ext>   # 原件（默认 30 天）
├── playback/{transcript_id}.m4a                # 播放音频（默认 90 天）
├── live/{session_id}.m4a                       # 实时会话录音（save_audio）
└── exports/{job_id}/{filename}                 # 导出产物（默认 7 天）
```

中间文件（`tmp/`、normalized WAV）只落本地临时目录，不进入对象存储。

上传先写 `uploads/{yyyy}/{mm}/{upload_id}/incoming.<ext>`，complete 将同一份经过大小/哈希校验的快照写入 `original.<ext>`，最终对象不签发客户端 PUT。incoming 对象保留 deleted 注册记录，预签名到期后再等待 24h 清理，以支持 complete 回滚重试并避免未过期 PUT 改写原件。ready 对象用量不包含 staging；未到期 pending 按声明字节预留配额。

清理任务（Celery beat，每小时）：
- 扫描 `files`：`status='ready' AND expires_at < now()` → 仅释放已到期且尚未释放的 file_references，重算 ref_count 与下一到期时间。最后一条引用释放后才删对象并置 deleted，写审计 `storage.cleanup`；对象删除失败不提交引用释放，重试删除须幂等。
- 中间 WAV：任务成功即删；失败保留 24h 后清理。
- `tmp/` 超 24h 删除。
- 孤儿对象巡检（每日）：对象存在但无 files 记录超 24h → 告警，不自动删除。

---

## 15. 审计事件清单

`auth.login`、`auth.login_failed`、`auth.refresh_reuse`、`auth.logout`、`auth.change_password`、`transcript.create`、`transcript.update`、`transcript.delete`、`transcript.share`（member add/remove/change）、`transcript.lock`、`transcript.unlock`、`transcript.restore`、`transcript.export`、`summary.generate`、`live.start`、`live.stop`、`live.viewer_join`（节流记录）、`admin.user.create`、`admin.user.update`、`admin.user.reset_password`、`admin.engine.create/update/delete/test`、`admin.settings.update`、`storage.cleanup`、`retention.cleanup`。

---

## 16. 与总体设计的澄清与偏差

1. **批量编辑接口**：总设写单段 PATCH；本文收敛为 `PUT /segments` 批量原子保存（减少版本碎片、支持并发基线校验）。
2. **实时会话的转写记录创建时机**：总设写「结束后生成」；本文改为 `start` 时即创建（status=processing），保证观众 backlog 从 DB 读取、断线补拉一致；结束后置 done。
3. **锁定语义**：锁定作用于「当前最新版本」，解锁生成新版本号。
4. **搜索实现**：中文全文用 pg_trgm `ILIKE`，不引入分词扩展。
5. **实时说话人**：v1 仅会后补跑（需留存音频），不广播。
6. **流式策略可插拔**：策略 A（固定窗口 + 回填）与策略 B（LocalAgreement）同协议；默认策略由 M2 对比实验决定（§6.3）。
7. **结构化摘要**：`summaries.structured` 与模板 `output_mode` 为优化新增（§10.1）。
8. **ASR 服务化**：M4 抽独立推理服务（§10.3）；M1–M3 仍用进程内适配器，接口保持一致。
9. **存储子系统**：新增 `files` 注册表与 MinIO 对象存储（总设 §4.9）；原件/播放音频/导出分层留存，中间 WAV 即删。

---

## 17. 复审补充约定（v1.0，实现前必读）

以下为实现层此前未写死的约定，避免不同开发者各自发挥导致返工。

### 17.1 实时管线的部署位置

- v1（M2–M3）：实时识别管线运行在 **WS 网关进程内**（单机部署，asyncio），GPU 推理经 ASR 适配层异步调用；同一进程内每个会话串行处理。
- 网关必须仅运行一个进程（不要配置 `--workers >1`）。启动时先完成旧 live/ending 恢复，未完成前 start 返回 `LIVE_BACKEND_UNAVAILABLE`；首次部署允许在 API 启动后执行 Alembic，恢复后台等待迁移就绪。
- 文件转写在 Celery worker；两者通过 Redis 事件与 DB 解耦。
- M4 ASR 服务化后，网关改为调用 `asr_service`（§10.3），管线逻辑不变。
- 网关进程重启：进行中的会话置 `failed`（已入库段落保留），观众收到 `session_ended`（含 failed 标记）；host 可重新开会话。

### 17.2 并发上限与资源仲裁

- v1 同时活跃会话数 = 1（`max_concurrent_live`，默认 1）；超限 `start` 返回 409 `LIVE_CONCURRENCY_LIMIT`。
- 实时会话进行中，文件转写任务进入 gpu 队列排队（优先级低于 live）。
- M4 服务化后由 `asr_service` 队列仲裁，可按显存上调上限。

### 17.3 识别期间的记录状态

- live 会话的 transcript 在 `start` 时创建（status=processing），段落随 final 入库。
- processing 期间禁止编辑、版本、导出等操作（409 `TRANSCRIPT_PROCESSING`）；成员仅可通过会话入口只读。
- finalize 完成后 status=done，权限恢复为常规记录规则。

### 17.4 收尾竞态

- `stop` 后：停止接收新帧（保留 30s 宽限缓冲）→ 等待 in-flight partial/revise（`asyncio.gather`，超时 30s）→ flush 尾段 final → 音频归档 → 状态流转。
- finalize 任务幂等：以状态判断防重复执行。

### 17.5 音频时钟与重采样

- 采集端：优先 `AudioContext({sampleRate: 16000})`；不支持时按设备采样率采集并在本地线性重采样到 16k。Agent 端同理（sounddevice 请求 16k，失败则重采样）。
- 服务端唯一时钟 = 已接收样本计数；`session.started_at` 为墙钟基准，段落时间戳一律由样本数换算，不信任设备时钟；每 30 分钟用帧计数校准 `transcript.duration_ms`。
- 允许非 20ms 整数倍帧，缓冲层对齐到 20ms 粒度。

### 17.6 WS 鉴权

- 令牌走 `Sec-WebSocket-Protocol`（见 §5.1/5.2），不放入 URL；网关日志对载荷脱敏。

### 17.7 任务重试幂等

- 文件转写重试前先清空该 transcript 的 segments/speakers 再写入，保证不产生重复段落。
- 导出/摘要按 job id 幂等，产物覆盖写。

### 17.8 WS 背压

- 每个观众连接维护发送队列（上限 200 条）；溢出时丢弃最旧 `partial`；`final`/`revise`/`session_ended` 不得丢弃（队列满则断开连接，客户端重连补拉）。

### 17.9 内容安全

- 转写文本按纯文本渲染（默认转义）；摘要 Markdown 必须经 DOMPurify 清洗后再渲染，禁止直接 `v-html` 输出 LLM 原文。
- 文件名、标题在导出时 sanitize；审计 detail 不记录正文。

### 17.10 部署要点

- PDF（weasyprint）容器必须安装 CJK 字体（`fonts-noto-cjk`），否则中文为方框；CI 增加一次中文 PDF 导出冒烟。
- 时间存储一律 UTC，前端按本地时区展示。
- pg_trgm 对 <3 字符查询不走索引，v1 接受。
- MinIO 数据卷挂载独立数据盘并纳入备份（`mc mirror` + `pg_dump`）；容器镜像使用固定版本。
- 多观众加入策略维持「登录可见」；如需名单制，后续加 `session_members`。

### 17.11 存储与文件约定

- 所有非结构化对象必须经 `files` 登记与 BlobStore 读写，禁止业务代码直接拼磁盘路径（本地驱动也只是 BlobStore 的实现）。
- 播放器只读 `playback_audio`（m4a 48kbps）；原件仅按权限下载；归一化 WAV 是中间产物，不入对象存储、成功即删。
- 上传两段式（init → 预签名直传 → complete）；complete 校验大小与 sha256，失败 `UPLOAD_INCOMPLETE`。
- 删除经 files + file_references：每条引用只释放一次，最后一条释放才删对象；清理以 files 到期索引定位，再释放到期引用，不扫桶。
- 版本快照上限：每 transcript 保留最近 50 版，锁定版本不参与清理（防止 JSONB 膨胀）。

### M1-7 文件流水线实施补充

- 迁移 0005 建立设计中的 engine_configs、speakers、segments、usage_records；jobs 增加 nullable text `engine_snapshot_encrypted`，创建时用 FERNET_KEY 固化 `{engine_id, provider, config}`，参见 reports/m1-7-design-change-proposal.md。
- `python -m app.services.engines --provider faster_whisper --model large-v3` 幂等初始化默认引擎，不覆盖已有默认；显式 `--provider mock_asr` 仅供开发演示。没有默认启用引擎、加密密钥错误或配置损坏时返回 ENGINE_UNAVAILABLE，不隐式切换 mock。开发 Compose 密钥只用于本机，正式环境须独立生成并备份。
- POST /api/transcripts 检查文件夹归属和引擎能力、原子消费上传引用；默认语言 zh、diarize=false，标题缺省为未命名转写。提交后发布生产任务 app.workers.transcribe.file（gpu 队列，在 CPU 开发模式仍消费），队列消息仅 job UUID。队列临时故障不丢已提交任务，API 每 10 秒补发最多 20 个尚未启动的任务；已启动任务保留既有退避语义。
- Worker 先清理旧 segments / speakers，原件经 FileReference 与 BlobStore 下载、归一化，ASR 段落回调计算 10～85% 进度，播放转码后 90%；最终事务锁定 owner 和 job，登记受管播放音频、批量保存段落、更新 duration_ms/char_count/audio_expires_at、写入 usage_records 与 job done/100%。结束和计费原子提交，崩溃重投不重复计费；取消状态不会被成功或失败覆盖。

### M1-8 查询与播放实施补充

- 迁移 0006 建立已设计的 transcript_members。读取权限统一按 owner → edit/view 成员 → NOT_FOUND 判定；管理员无隐式读取他人正文或音频的权限；软删始终不可见，成员撤销即时影响下一次鉴权请求。成员管理接口仍归 M4-4。
- GET /api/transcripts 与 /{id}/segments 使用 `{items,total,page,page_size}`，page≥1、page_size=1..100，列表默认 20，段落默认 100；列表按 sort 对应列倒序、id 升序稳定分页，段落按 seq 升序。folder_id 只接受当前用户文件夹，recursive 默认 true，递归限制同 owner；q 对标题及段落做不区分大小写的字面子串匹配，不把 %/_ 当通配符；tag 传当前用户的标签 UUID。
- 详情包含设计元信息、speakers、my_permission、latest_summary（M3 摘要前为 null），额外包含 latest_job `{id,status,progress,error}`（无配置/worker 信息），供成员查看出稿进度与刷新恢复；任务取消仍仅 owner 可调用现有 jobs 接口。
- GET /{id}/audio 默认 302，kind=playback|original 默认 playback。鉴权后通过 FileReference 查找独立有效产物，过期/未生成 410，签名 1h，响应 no-store/no-referrer。浏览器原生音频不能为媒体请求设置 Bearer，fetch 也不能读取手动重定向的 Location，因此增加可选 `redirect=false` 返回 200 `{url,expires_at}`；该分支使用完全相同的鉴权与签名，不将 JWT 放进 URL。原生播放器随后直接向对象存储发 Range 请求；local / S3 均返回 206。签名 URL 在 TTL 内是能力链接，成员撤销后已有链接按既定 TTL 到期，新链接立即拒绝。

### M1-9 前端实施补充

- Vue 工作台接真实登录/首登改密、退出、列表搜索分页、上传对话框及详情路由 `/transcripts/:id`。先改密再 GET /auth/me 更新当前用户；清理输入的密码。状态集中在 Pinia，退出/路由切换使未完成旧请求失效，防止其他账号的内容回填。
- 浏览器以 4MiB 块计算 SHA-256（hash-wasm/MIT），不整份读入大文件。init 后按返回能力地址直传或鉴权 proxy PUT，进度依次展示校验文件/上传/验证音频/创建任务；完成校验前不创建转写。直传客户端不带登录 Authorization，proxy 复用 Bearer；离开页面中止上传。
- 详情处理中每 2 秒读取元信息与 latest_job，终态停止轮询；owner 可取消。出稿后分页显示纯文本段落、签名原生音频及时间轴，高亮时间基于毫秒；点击段落设置 currentTime 并播放，播放/拖动更新高亮，可关闭跟随滚动。分页提供加载更多；语音为空与音频不可用分别展示。此阶段不提供 M3 编辑/导出或 M4 成员管理入口。
- 媒体签名存于组件内存，默认 1h；点段时临近过期重新获取，加载失败可手动重取。不将访问令牌放入媒体 URL 或传给 S3。既有 localStorage 会话恢复和单次并发刷新保留。浏览器联调证据见 reports/m1-9.md。

### M1-10 审计基础实施补充

- `services.audit.record` 只加入调用方事务，不自行提交；写 actor/action/target_type/target_id/ip/user_agent，默认空 detail，不从请求正文构造审计详情。用户代理去控制字符并截断为 1024 字符；IP 来自已验证的连接信息，非法值记 null，不相信请求自行传入的 X-Forwarded-For。
- 既有登录/失败/改密/登出/refresh 重用及用户管理审计复用统一写入；新增 transcript.create 与转写、job、文件引用同事务。创建回滚或输入错误不产生成功创建日志；队列临时故障后创建成功的审计仍保留。
- 登录失败行为保留既定独立提交，用于记录认证失败而不存输入账号/密码/令牌。审计查询与管理界面仍归 M4-7；M1-10 通过数据库断言验证。

### M2-7～10 实施补充

- 主持端 `/live/new` 创建后进入 `/live/:id`。登录态 `GET /api/folders` 返回本人文件夹树（id/name/children，按 sort_order/name/id 排序）。AudioWorklet 混合声道、重采样到 16kHz，按 320 点送 PCM，结束前送不足一帧的剩余样本。浏览器同时提供 `pcm.v1` 和 `capture.<token>` 两项子协议；选择前者，不回显凭据。
- 由于 VAD、ring 和临时录音在单进程网关，HTTP 或 WS 的 stop 提交后由网关运行 live_finalize，不将内存状态传给 Celery。按作业状态认领，尾段入库后将私有 WAV 转成 AAC/m4a 并登记引用；无录音时跳过。成功事务同步稿件目录与统计、计量记录、作业和会话终态，提交后通知。中断恢复沿用 §17.1，保留已确认文本。
- 离线 faster-whisper 的实时短窗使用 beam_size=1、temperature=0、no_repeat_ngram_size=4、max_new_tokens=min(192,24+duration_ms//60)，上下文截取末 96 字符，英语模式把中文分隔句号替换为空格，避免提示重复导致积压；文件模式不变。
- 观众页 `/live/:id/view` 登录或首登改密后回到原链接。WS 通过鉴权并校验会话后记录 `live.viewer_join`，按用户和会话节流 60s，不授予稿件成员权限。断线退避期间按 3s 轮询，恢复前台时从上次 seq 前两段补拉并合并修订；保留最新 500 段，历史按页回溯。常亮依次尝试 Wake Lock、静音视频、手动设置提示。

### M2-11～12 实施补充

- T1 使用 WS 接收 PCM 时的单调时钟，按有效样本位置映射至 20ms 帧，最多缓存 7500 帧的时间索引。T2 为 Redis publish 事务完成时间。结束时 live_latency 输出 seg_partial/seg_final 的 first、last 两种分布（nearest-rank，毫秒），未匹配项计入 missed，空分布只报 count。时钟不进入 WS 消息。
- 固定窗口保留原有 2s 预览、12s 强制切分。LocalAgreement 每隔至少 1s 解码未确认后缀，连续两次公共前缀达到 2 个词才确认，汉字逐字、英文按词；用前缀字符比例估计样本边界。每句最多 15s，跨 Silero 块时按样本拆分。静音、强制切分或停止时收尾，末次空识别保留最近候选，非强制切分沿用相邻段回填。
- LocalAgreement 用同一 seq、seg_id=f-{seq} 推送累计 seg_partial 与 seg_final，首次确认插入段落，其后在同一行扩展 end_ms 和 text；事务提交后通知。观众侧只接收同序号更晚的确认，预览仅显示未确认后缀。HTTP 补拉后 WS 游标重叠最后一段，客户端忽略过时结果；seg_revise 仍单独处理。

### M3-1～3 实施补充

- 迁移 0009 建立 transcript_versions。已完成稿件详情增加 locked。稿件行锁串行化写入和授权变更，锁内复核成员。PUT segments 接受 §4.3 的变更集，省略字段不变，speaker_label 为 null 取消指定，新增标签只在本稿内创建。重复或外稿段落、空白文本、非法时间及起点逆序返回 422，整批回滚。版本冲突 409 附 detail.current_version。
- GET versions 返回倒序元数据数组，GET versions/{no} 附 snapshot。保存、手动快照和恢复先存旧稿再递增；锁定只冻结当前版本，解锁保留该历史快照并递增，历史锁定版本不参与最近 50 个普通快照清理。恢复按 label 重建映射和段落，工作副本可编辑。各写操作返回 version_no。编辑端按字段合并，冲突时保留本地草稿、展示服务器版本，用户确认后再次提交。
- §4.2 成员管理按开发计划 M3-3 交付。仅所有者可 GET members（数组）、GET members/lookup?username=（精确匹配活动用户名，仅返回 user_id）、POST members（201）、PATCH members/{user_id}（200）、DELETE members/{user_id}（204）。拒绝自邀和重复邀请。读者不可保存，编辑成员不能管理成员，未获分享的用户包括管理员返回 404。审计动作 transcript.share 的 detail 记录 action、user_id、permission，不包含正文。

### M3-4～6 实施补充

- GET /api/folders 保留嵌套树格式；POST 接受 name、可选 parent_id/sort_order；PATCH /api/folders/{id} 更新这些字段，parent_id=null 移至顶层。禁止跨用户引用和成环；有子目录、稿件或未结束的实时会话引用时 DELETE 返回 409 FOLDER_NOT_EMPTY。PATCH /api/transcripts/{id} 支持改标题、移动到稿件所有者的目录或传 null 移出，拒绝只读成员和处理中稿件。
- 迁移 0010 新增 tags、transcript_tags。GET /api/tags 及详情、列表行的 tags 均只返回当前用户的 {id,name,color}。POST /api/tags、PATCH/DELETE /api/tags/{id}，名称 1～32 字符，颜色为 #RRGGBB，同用户重名 409 TAG_DUPLICATE。PUT /api/transcripts/{id}/tags 使用 tag_ids 替换自己的标签，空数组清除；共享成员的个人标注互相隔离，不修改正文和版本。
- 搜索 q 使用标题和段落原列 ILIKE 配合既有 gin_trgm_ops，转义斜线、百分号、下划线；可同时传 folder_id、recursive、tag 和 sort。工作台默认递归，支持创建时间、更新时间或时长倒序。

### M3-7～8 实施补充

- 迁移 0011 为 jobs 增加 requested_by（users 外键）、export_config（JSONB 格式与选项）、output_id（files 外键），ref_id 指向稿件。已完成稿件的所有者、编辑和只读成员均可发起；任务查询与取消限仍有读权限的发起人。审计详情仅记录格式和任务 ID。
- default 队列执行导出。worker 在读取时对稿件加共享锁，取同一版本的标题、说话人、段落，释放锁后渲染。写入前检查任务归属、取消状态、账号与权限。
- 下载 JWT 的 aud 为 export，sub 为任务 ID，以完成时间为基准每小时换签。持链接者可兑换，兑换时复核发起人状态、稿件权限和文件引用。过期或伪造返回 401，文件过期返回 410。302 响应禁止缓存，存储链接有效期不超过 JWT 和文件剩余有效期；撤权会阻止后续兑换，已签出的存储链接在自身到期前仍有效。
- 详情页按版本预览历史段落和说话人，编辑者可保存快照、锁定、解锁及确认恢复。恢复保留原稿并递增版本；切换版本清除旧导出链接。会议摘要仅展示空态。

### M4-1～3 实施补充

- POST /api/transcripts 的 diarize 默认关闭。开启时若缺少本地模型配置，创建返回 503 ENGINE_UNAVAILABLE，detail.feature=diarization，未消耗上传引用。worker 完成 ASR 后复用同一归一化 WAV 进行离线分离。按首次出现分配 speaker_1 等标签，同人区间先合并；在段落内覆盖时长唯一最长且严格超过一半才标注。归属不明保留 null。只为被引用的说话人建行，与段落一起提交。实时会后分离另见 M4-10。
- PATCH /api/transcripts/{id}/speakers/{sid} 支持 display_name（1～64 字符，null 恢复默认名）和 color（#RRGGBB），至少一项。成功返回 {version_no}。持稿件锁校验 owner/edit，保存原版本快照，更新显示属性和版本号，label 稳定不变。锁定返回 423，跨稿件 ID 返回 404；审计不记录显示名。
- app.services.llm.build_engine 显式支持 openai_compat（base_url 含所需版本前缀）、ollama（服务根地址）和 mock_llm。generate 返回 content、model、prompt_tokens、completion_tokens，缺失用量为 null。structured 仅选择 JSON 请求模式；模板、持久化及结构校验分别由 M4-4、5、15 完成。

### M4-4～6 实施补充

- 0012 新增 summary_templates、summaries 和按稿件与创建时间查询的索引。内置会议纪要、待办提取、关键词，允许编辑，禁止删除。自动任务按内置会议纪要的固定 ID 取模板。管理员 GET/POST /api/admin/summary-templates、PATCH/DELETE /api/admin/summary-templates/{id}，接受 name、prompt、output_mode（目前 md，结构化输出随 M4-15）。普通用户 GET /api/summary-templates。只允许 title、language、transcript 三个 Jinja2 变量。
- POST /api/transcripts/{id}/summaries 接受 template_id，省略时使用会议纪要。已完成稿件的拥有者和成员可发起及查阅。取历史和单条结果见 §4.6，稿件详情 latest_summary 返回最新一条。前端使用 marked 解析和 DOMPurify 标签白名单清洗，复制原始 Markdown。
- 手动创建和文件/实时完成时的自动触发共用 enqueue。策略按用户、全局、manual 顺序解析。任务 ref_id 指向摘要，requested_by 为发起人，模板原文与加密引擎快照在入队时保存。执行时读取同一版本的段落，按说话人拼接，截断到 64000 字符并记录截断事件。用量按摘要写入 model、tokens_in、tokens_out。失败不更改转写，队列未发出可由调度器补发。
- 管理员 GET/POST /api/admin/engines、PATCH/DELETE /api/admin/engines/{id}，同类引擎通过 is_default=true 原子切换。默认引擎不能停用或删除。配置 Fernet 加密；只返回 config_preview，密钥掩码不可回填，改地址时须重填原有密钥。POST /api/admin/engines/{id}/test 返回 ok、latency_ms 和可选通用错误码。后台路由 /admin。
