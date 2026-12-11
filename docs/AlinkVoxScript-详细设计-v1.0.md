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
- 软删除仅 `transcripts.deleted_at`；列表、详情默认过滤。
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
| POST /refresh | `{refresh_token}` | 新 access + 轮换后 refresh |
| POST /logout | `{refresh_token}` | 204，吊销 refresh |
| POST /change-password | `{old_password, new_password}` | 204；成功后 `must_change_password=false` |
| GET /me | — | 当前用户信息 |

登录限流：同用户名+IP 5 次失败/5 分钟 → 429，审计 `auth.login_failed`。

#### M1-1 密码与初始化约定

- 用户模型与 users DDL 沿用 Sprint 0，无新增表结构。密码使用 pyca/bcrypt 的 `$2b$` 格式，cost=12；每次哈希使用随机盐。哈希与校验在线程中执行，不阻塞异步事件循环。
- 设置新密码至少 8 个字符，UTF-8 编码最多 72 字节且不含 NUL；不静默截断、不预哈希后伪装成原 bcrypt。非法新密码返回 VALIDATION_ERROR，校验非法输入或损坏哈希视为凭据不匹配。
- 凭据服务将用户名不存在/密码错误统一为 AUTH_INVALID_CREDENTIALS；不存在用户也执行同成本占位 bcrypt 校验。密码正确后才检查 disabled，返回 ACCOUNT_DISABLED；must_change_password 不阻止验证登录凭据，M1-2 限制后续业务访问。
- 管理员初始化：`python -m app.cli seed-admin --username <name> --display-name <name>`。默认通过终端隐藏输入并确认；`--password-stdin` 从标准输入读取一行，去掉一个末尾换行，保留密码中的空格；不提供密码命令参数或默认管理员密码。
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

两段式上传：`POST /api/uploads/init`（filename/size/sha256/content_type）→ 客户端用预签名 URL 直传 MinIO → `POST /api/uploads/{id}/complete`（校验大小/哈希）→ `POST /api/transcripts {file_id}`；`upload_mode=proxy` 时由 API 流式转存。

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

| 方法/路径 | 说明 |
|---|---|
| POST / | `{title, language, diarize, save_audio, engine_id?, folder_id?}` → 201 会话（status=idle） |
| POST /{id}/start | 仅 host；生成采集令牌 → `{capture_token, ws_url}`；**同时创建 transcript（status=processing，source=live）并回填 transcript_id**，status→live |
| POST /{id}/stop | 仅 host；status→ending，提交 finalize 任务 |
| GET /{id} | 会话信息（观众可访问） |
| GET /{id}/segments?since_seq=&limit=200 | 已确认段落（backlog/断线补拉），观众可访问 |
| POST /{id}/rotate-capture-token | 仅 host；轮换采集令牌（旧令牌立即失效） |

### 4.6 摘要、导出、任务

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

---

## 5. WebSocket 协议详细

### 5.1 采集端 `/ws/capture/{session_id}`（令牌走子协议）

**连接**：`Sec-WebSocket-Protocol: capture.<token>`，令牌哈希比对 → 会话必须 `live`/`ending` 收尾宽限内；同会话已有活跃采集端且不在 30s 宽限内 → 关闭码 4009 `SESSION_CAPTURE_BUSY`。

**C→S**
- 二进制帧：PCM S16LE / 16kHz / mono，建议 20ms（640B），服务端兼容任意帧长。
- 文本帧：
  - `{"type":"start","source_type":"browser|agent|stream","device_name":"..."}`（首条，必须）
  - `{"type":"pong"}`（心跳回应）
  - `{"type":"stop"}`（请求正常结束，等价于调用 stop 接口）

**S→C**
- `{"type":"state","status":"live|ending|ended","session_id":"..."}`（连接成功后即发）
- `{"type":"seg_partial","seg_id":"u-12","text":"...","start_ms":12000,"end_ms":14800}`
- `{"type":"seg_final","seq":12,"seg_id":"f-12","text":"...","start_ms":12000,"end_ms":17300,"speaker":null}`
- `{"type":"seg_revise","seq":12,"seg_id":"f-12","text":"...","revised":true}`
- `{"type":"error","code":"...","message":"..."}`
- 心跳：服务端 15s 发 `{"type":"ping"}`，客户端 15s 内回 pong，否则断开。

**关闭码**：4001 令牌无效；4009 采集端冲突；4010 会话已结束；4011 音频参数不支持（采样率≠16k 由采集端负责重采样）。

### 5.2 观众端 `/ws/live/{session_id}?since_seq=<int>`（令牌走子协议）

**连接**：`Sec-WebSocket-Protocol: bearer.<base64url(jwt)>`，JWT 校验（任意登录用户）；会话须 `live/ending/ended`。

**S→C 顺序**：
1. `{"type":"session_state","session_id":"...","title":"...","status":"live","language":"zh","diarize":false,"started_at":"..."}`
2. `{"type":"backlog","segments":[...],"has_more":false}`（按 since_seq 之后、seq 升序，单批 ≤500）
3. 实时事件流：`seg_partial` / `seg_final` / `seg_revise` / `session_ended {transcript_id}`
4. 心跳同上。

**C→S**：`{"type":"pong"}`；无其他控制消息（观众端只读，暂停/回溯纯客户端行为）。

**幂等**：客户端以 `seg_id` 覆盖 partial、以 `seq` 去重 final/revise；重连携带 `since_seq=已收到的最大 seq`。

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
| MIN_SEGMENT_MS | 1000ms | 不足不切（避免碎句） |
| MAX_SEGMENT_MS | 12000ms | 强制切分上限 |
| PARTIAL_INTERVAL_MS | 2000ms | partial 节流 |
| PARTIAL_MAX_INFLIGHT | 1 | 同时进行的 partial 任务数 |
| REVISE_WINDOW_MS | 25000ms | 回填最多合并最近 2 段 final 的音频 |
| REVISE_SIMILARITY | 0.95 | difflib ratio 低于此值才发 revise |
| REVISE_MAX_PER_SEG | 1 | 每段最多回填一次 |
| CONTEXT_FINALS | 2 | final 识别时拼入的上一段文本数 |
| RING_BUFFER_SECONDS | 30 | 回填所需音频保留 |
| STRATEGY | `fixed_window` | 流式策略：`fixed_window` / `local_agreement` |
| AGREEMENT_DECODE_INTERVAL | 1000ms | LocalAgreement 解码间隔 |
| AGREEMENT_MIN_COMMIT | 2 词 | 稳定前缀最小确认长度 |
| AGREEMENT_BUFFER_MAX | 15000ms | 未确认缓冲上限，超过强制收尾 |

### 6.2 主循环伪代码（策略 A：固定窗口 + 回填）

```python
# 每收到一帧 PCM：
buffer.append(frame)
segment_buf.append(frame)
speech = silero.predict(frame)          # 概率 > 阈值
silence_ms = 0 if speech else silence_ms + FRAME_MS

if segment_ms(segment_buf) >= MIN_SEGMENT_MS and silence_ms >= CUT_SILENCE_MS:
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
- 策略选择：`system_settings.streaming_strategy` 或会话参数；M2 对比实验后确定默认。

### 6.4 会话状态机

```
idle ──start──▶ live ──stop/采集端 stop──▶ ending ──finalize 完成──▶ ended
live/ending ──异常(管线崩溃/最终化失败)──▶ failed（保留已确认段落）
idle ──start 重复──▶ 409 SESSION_STATE_INVALID
```

- `start` 时事务内：创建 transcript（processing）→ 生成令牌哈希 → status=live → 建 Redis state。
- `ending` 期间：拒绝新的 `start`，允许旧采集端在 30s 宽限内补发残余帧；finalize 任务执行（flush 尾段 → 音频 WAV 化 → 统计 duration/char_count → status=ended → 可选自动摘要）。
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

- 独立目录 `agent/`：Python 3.11 + `sounddevice`（WASAPI/ALSA）或 ffmpeg 子进程式采集。
- 配置：服务器地址、会话 ID、采集令牌（命令行或配置文件）；`agent --list-devices`、`agent --session <id> --device <n>`。
- 与浏览器共用 WS 协议；`source_type=agent`；本地缓冲 2s，断线重连补发（超 30s 丢弃并告警）。
- 安装包形态：提供 `run_agent.bat`/`run_agent.sh` + 依赖锁文件；后续可打 PyInstaller 单文件。

### 7.3 网络音频流拉取（M5，可选）

- 后台配置流地址（RTSP/SRT）与采样参数；`ffmpeg -i <url> -f s16le -ar 16000 -ac 1 -` 输出管道 → 注入 ingest。
- 断流自动重连（退避 5s），状态上报会话面板。

---

## 8. 文件转写管线详设

1. 上传：两段式入 MinIO（前缀 `uploads/{yyyy}/{mm}/{uuid}/original.<ext>`），`files` 登记 `upload_original`（`expires_at=原件留存天数`，默认 30 天）；超出 settings 上限 → 413；扩展名白名单 + ffprobe 校验 → 415；配额校验 → 413。
2. ffmpeg 归一化：临时下载副本 → `-vn -ac 1 -ar 16000 -c:a pcm_s16le` 中间 WAV（识别用，不入对象存储、完成后删除）；失败 → job failed（`MEDIA_DECODE_FAILED` 记 error 字段）。
3. ASR：faster-whisper 内置 VAD 分块（30s 窗口），`beam_size=5`，`language` 显式传入；进度 = 已处理时长/总时长。
4. 可选分离：pyannote → 说话人区间；按交叠比例（>50%）绑定到段落，生成 speakers。
5. 转码播放音频：`-vn -ac 1 -c:a aac -b:a 48k -movflags +faststart` → `playback.m4a` 入 `playback/` 前缀，登记 `files(kind=playback_audio)`（默认 90 天）；播放器只读这一份。
6. 入库：segments 批量写（每 100 段一批），更新 duration/char_count，status=done；写 usage_records。
7. 自动摘要（settings `summary_trigger=auto`）：入队 summarize，模板取默认（内置「会议纪要」）；失败不影响转写状态，摘要单独置 failed。

重试策略：任务执行异常重试 1 次（Celery `autoretry_for` + backoff 60s）；仍失败置 failed 并记录 error。

---

## 9. 版本、编辑与锁定详设

- 快照生成时机：批量保存前、手动快照、恢复、解锁、锁定。
- 版本号：`transcript.current_version` 单调递增；快照里保存的是**变更前**状态，version_no=变更前 current_version。
- 锁定语义：锁定记录在最新版本的 `locked=true`；`current_version` 对应版本锁定时，后续编辑一律 423；解锁 = 新增版本（内容不变）+ 解锁标记，允许编辑。
- 并发：批量编辑以 `base_version` 做乐观锁；两个编辑者同时保存，后者 409。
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

`auth.login`、`auth.login_failed`、`auth.refresh_reuse`、`transcript.create`、`transcript.update`、`transcript.delete`、`transcript.share`（member add/remove/change）、`transcript.lock`、`transcript.unlock`、`transcript.restore`、`transcript.export`、`summary.generate`、`live.start`、`live.stop`、`live.viewer_join`（节流记录）、`admin.user.create`、`admin.user.update`、`admin.user.reset_password`、`admin.engine.create/update/delete/test`、`admin.settings.update`、`storage.cleanup`、`retention.cleanup`。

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
