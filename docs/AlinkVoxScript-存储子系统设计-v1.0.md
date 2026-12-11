# AlinkVoxScript（声笺）· 存储子系统设计 v1.0

> 上游文档：`docs/AlinkVoxScript-系统设计-v1.0.md`、`docs/AlinkVoxScript-详细设计-v1.0.md`
> 决策：生产使用 **MinIO（S3 兼容）对象存储**；开发/降级使用本地目录驱动；上传原件默认保留 **30 天**（可配）；规划规模 **≤500 用户 / 2TB 数据盘**。

---

## 1. 背景与问题

原设计只写了「本地 `STORAGE_DIR` + 留存天数」，没有回答数据规模增长的问题：

- 归一化 WAV（16kHz/16bit/mono）≈ **115MB/小时**，与原件长期双份保存；
- 原始上传（mp3 64kbps）≈ 29MB/小时；视频原件 1–2GB/小时；
- 实时会话音频又一份 WAV；
- 所有文件散落在目录中，没有注册表、配额、生命周期与容量监控。

按 500 用户 × 10 小时/月估算，现状约 **575GB/月** 的增量，500GB 磁盘一个月即满，且无法回答「哪些文件属于谁、何时该删、删了影响什么」。

## 2. 设计目标

1. **统一受管**：所有非结构化对象（原件、播放音频、会话录音、导出产物、预留附件）经 `files` 注册表与 `BlobStore` 读写；
2. **分层生命周期**：不同产物不同留存，只删文件不删文本；
3. **低成本长期化**：识别中间 WAV 即删；播放音频转码为 m4a（≈22MB/小时）；
4. **可观测与可控**：配额、用量看板、磁盘阈值告警；
5. **可扩展**：换 NAS/外部 S3 只改配置，业务代码不动。

## 3. 架构

```
浏览器/Agent ──预签名 PUT──▶ MinIO（bucket: voxnote）
                              ▲          ▲
API（uploads/init、complete、播放 302）    │
                              │          │
Worker（转码→上传；清理任务）──────────────┘
                              │
                        PostgreSQL: files 注册表（事实源）
```

组件：

| 组件 | 职责 |
|---|---|
| `BlobStore` 抽象 | `put_stream / get_stream / delete / presign_put / presign_get / stat`；驱动 `local` 与 `s3`（MinIO） |
| `files` 注册表 | 每个对象的元数据与生命周期（DDL 见详细设计 §2.1） |
| 上传两段式 | `init` 发预签名 → 客户端直传 → `complete` 校验登记 |
| 转码 | 播放音频 m4a（48kbps）；识别用 WAV 为临时中间产物 |
| 清理任务 | 每小时扫描 `files.expires_at`；每日孤儿对象巡检 |
| 统计接口 | 按类型/用户汇总用量、磁盘水位 |

## 4. 对象类型与生命周期

| kind | 内容 | 产生时机 | 默认留存 | 删除影响 |
|---|---|---|---|---|
| `upload_original` | 用户上传的音频/视频原件 | 上传 complete | **30 天**（`original_retention_days`） | 文本与播放不受影响；不能重新识别/下载原件 |
| `playback_audio` | 播放音频 m4a（AAC 48kbps mono） | 转写完成 / 会话结束 | **90 天**（`playback_retention_days`） | 详情页不可回放；文本保留 |
| `live_recording` | 实时会话录音 m4a | 会话结束且 `save_audio=true` | 同 `playback_audio` | 不可回放；文本保留 |
| `export` | docx/pdf/md/txt 导出产物 | 导出任务完成 | **7 天**（`export_retention_days`） | 需重新导出 |
| `attachment`（预留） | 会议资料附件（PDF/PPT 等） | 后续版本 | 随记录 | — |
| 中间 WAV | 识别用 16k mono | 转写任务中 | **成功即删；失败保留 24h** | 不出现在 `files`，不对外 |

要点：

- 播放器**只**使用 `playback_audio`；原件仅按权限下载。
- 视频不转码视频，仅抽取音轨（`-vn`），原件按 30 天清理。
- 实时会话 `save_audio=false`：不产生 `live_recording`，仅保留文本。

## 5. 数据模型（概要）

`files` 表（完整 DDL 见详细设计 §2.1）：

| 字段 | 说明 |
|---|---|
| `owner_id` | 归属用户（配额与权限统计口径） |
| `kind` | 上表五种类型 |
| `transcript_id / live_session_id` | 兼容字段；完整归属以 file_references 为准 |
| `storage / object_key` | 后端类型与对象键，联合唯一 |
| `mime / size_bytes / duration_ms` | 元数据 |
| `sha256` | 去重与完整性校验 |
| `ref_count` | 引用计数（去重复用） |
| `status` | `pending / ready / deleted` |
| `expires_at / deleted_at` | 下一条引用到期时间 / 对象删除时间 |

索引：`(owner_id, kind)`、`(transcript_id)`、`(owner_id, sha256)`、`(expires_at) WHERE status='ready'`。

新增 `file_references`：`id`（上传使用 upload_id）、`file_id`、`owner_id`、`transcript_id/live_session_id`（可空）、`expires_at`、`released_at`、`created_at`；完整 DDL 见详细设计 §2.1。每条引用独立留存，released_at 保证释放幂等；files.ref_count 为未释放引用数，files.expires_at 为其中有期限引用的最早到期时间。

**事实源原则**：`transcripts.audio_path` 降级为历史兼容字段，新逻辑一律通过 `files` 定位播放音频。

## 6. 接口契约

### 6.1 BlobStore

```python
class BlobStore(Protocol):
    async def put_stream(self, key: str, stream: AsyncIterator[bytes], *, content_type: str) -> None: ...
    def get_stream(self, key: str, *, offset: int = 0, length: int = 0) -> AsyncIterator[bytes]: ...
    async def delete(self, key: str) -> None: ...
    async def presign_put(self, key: str, *, ttl: int = 900) -> str: ...
    async def presign_get(self, key: str, *, ttl: int = 3600) -> str: ...
    async def stat(self, key: str) -> BlobStat: ...
```

`get_stream` 返回异步迭代器（调用时不 await，使用 async for），length=0 读到末尾；BlobStat 包含 size_bytes、content_type，缺失对象抛 FileNotFoundError。驱动异常归一为 STORAGE_BACKEND_UNAVAILABLE，不向客户端暴露凭据或对象存储原始响应。

本地驱动签名地址 `/api/storage/local/{key}` 绑定方法、对象键、到期时间（HMAC-SHA256），GET/HEAD 支持 Range；业务权限先于签名校验，客户端 PUT 只写 incoming。S3 使用 SDK SigV4；内部 endpoint 与浏览器可达的 public endpoint 分开配置，禁止签名后替换 host。

### 6.2 REST

| 方法/路径 | 说明 |
|---|---|
| POST `/api/uploads/init` | `{filename, size_bytes, sha256, content_type}` → `{upload_id, url, method:"PUT", headers, expires_at}`；校验格式/大小/配额 |
| POST `/api/uploads/{id}/complete` | 校验对象存在、大小与 sha256 → `{file_id}`（`pending→ready`） |
| GET `/api/transcripts/{id}/audio?kind=playback\|original` | 权限校验后 302 到预签名 GET（TTL 1h，支持 Range） |
| GET `/api/exports/{token}` | 校验签名后 302 到预签名 GET |
| GET `/api/admin/storage/stats` | 按 kind/用户汇总用量、磁盘剩余、配额使用 TOP N |

- 预签名 TTL：PUT 15 分钟；GET 1 小时。
- 预签名直传需要 MinIO 配置 CORS（允许前端 Origin 的 PUT/GET/HEAD）。
- `upload_mode=proxy` 时，`init` 返回 API 代理地址，由服务端流式转存（局域网小文件/兼容场景）。

## 7. 转码与去重

**转码参数**

- 播放音频：`ffmpeg -i original -vn -ac 1 -ar 16000 -c:a aac -b:a 48k -movflags +faststart playback.m4a`（≈22MB/小时）
- 识别中间产物：`-vn -ac 1 -ar 16000 -c:a pcm_s16le normalized.wav`，不入对象存储，成功后删除。

**去重**

- 客户端计算 sha256（大文件流式计算）；`complete` 时服务端校验大小与哈希。
- 同 `owner_id + sha256 + kind=upload_original` 且 `status=ready`：直接复用已有 files.id，新建 file_references，ref_count += 1；不跨 owner 去重。
- complete 以引用 id=upload_id 保证幂等；首次成功时间决定该引用的 30 天期限，重试不续期、不增加引用数。
- 原件先上传 incoming.<ext>，complete 从同一校验快照写 original.<ext>；客户端预签名不能改写最终对象。incoming 留 deleted 注册记录，PUT 到期后加 24h 由清理服务删除，不计 ready 用量。
- 创建转写原子消费当前用户一条未绑定的有效上传引用；没有可用引用返回 409 FILE_REFERENCE_UNAVAILABLE。另建转写需再 init/complete，最终仍复用对象。
- 删除/清理仅释放 released_at 为空的对应引用，重算 ref_count 与下一到期时间；最后一条引用释放才删对象并置 deleted。对象删除失败保留待释放状态，重试幂等；访问有效期按当前转写的引用判定。
- 原件、播放、导出分别持有引用；更改原件期限不会释放播放引用。已存在引用的期限不会随系统默认值改变而自动重算（后台调整存量规则在 M4 实现）。

## 8. 配额、监控与告警

- 同 owner 的配额预留、complete 去重与引用释放串行化；ready 唯一对象按实际字节计费，未到期 pending 预留声明字节。单次上限 max_upload_mb=2048（MiB）。
- 每用户配额 `storage_quota_gb`（默认 10GB，后台可调）；`init` 时校验，超限 `413 STORAGE_QUOTA_EXCEEDED`。
- 后台存储看板：按 kind 的用量与趋势、配额 TOP、MinIO 磁盘剩余。
- 磁盘水位：80% 后台横幅 + 告警日志；90% 拒绝新上传（`STORAGE_BACKEND_UNAVAILABLE` 或配额错误，本实现选择 STORAGE_BACKEND_UNAVAILABLE）。
- 每日孤儿巡检：对象存在但无 `files` 记录超 24h → 告警，不自动删除。

## 9. 部署（MinIO）

```yaml
# deploy/docker-compose.yml 片段（示意）
services:
  minio:
    image: minio/minio:<pinned>
    command: server /data --console-address ":9001"
    environment:
      MINIO_ROOT_USER: ${MINIO_ROOT_USER}
      MINIO_ROOT_PASSWORD: ${MINIO_ROOT_PASSWORD}
    volumes:
      - minio-data:/data        # 生产：挂载 2TB 数据盘 /data/minio
    ports: ["127.0.0.1:9001:9001"]
  minio-init:
    image: minio/mc:<pinned>
    depends_on: [minio]
    entrypoint: >
      sh -c "mc alias set local http://minio:9000 $MINIO_ROOT_USER $MINIO_ROOT_PASSWORD &&
             mc mb -p local/voxnote &&
             mc anonymous set none local/voxnote"
```

- 单桶 `voxnote`，前缀：`uploads/`、`playback/`、`live/`、`exports/`。
- 备份：每周 `mc mirror` 到 NAS/外置盘；数据库每日 `pg_dump`；恢复演练纳入 M4 运维手册。
- 扩展：`S3_ENDPOINT` 指向 NAS S3 网关或外部集群后 `mc mirror` 迁移，业务零改动。

## 10. 容量规划（≤500 用户 / 2TB）

| 场景 | 计算 | 稳态占用 |
|---|---|---|
| 播放音频 | 500 用户 × 10h/月 × 21.6MB/h × 90 天 | ≈ 324GB |
| 上传原件（音频，64kbps） | 500 × 10h/月 × 28.8MB/h × 30 天 | ≈ 144GB |
| 小计（纯音频） | + 系统/导出/余量 20% | **≈ 570GB** |
| 视频原件占比 10% | 500h/月 × 1.2GB/h × 30 天 | + ≈ 600GB → **≈ 1.2TB** |
| 视频原件占比 20% | 同上 | + ≈ 1.2TB → **≈ 1.8TB** |

结论：2TB 数据盘可覆盖 ≤500 用户且视频占比 ≤15–20%；超出时优先将 MinIO 卷切到 NAS，其次按 mime 缩短视频原件留存。

## 11. 迁移与回滚

- 当前无存量数据；M1 起直接启用 MinIO，本地驱动仅用于开发与降级。
- `local → s3` 迁移脚本：遍历 `STORAGE_DIR`，上传对象、回填 `files.storage/object_key/sha256`；迁移期 `storage_backend` 双读开关。
- 回滚：`STORAGE_BACKEND=local` 且恢复本地目录即可（对象键保持不变，路径同构）。

## 12. 错误码与设置项

| 错误码 | HTTP | 说明 |
|---|---|---|
| STORAGE_QUOTA_EXCEEDED | 413 | 超出用户存储配额 |
| STORAGE_BACKEND_UNAVAILABLE | 503 | 对象存储不可达 |
| UPLOAD_NOT_FOUND | 404 | 上传会话不存在 |
| UPLOAD_INCOMPLETE | 409 | 上传未完成或校验失败 |
| FILE_EXPIRED | 410 | 文件已过期清理 |
| FILE_REFERENCE_UNAVAILABLE | 409 | 没有可用于创建转写的空闲上传引用 |

设置项（`system_settings`）：`storage_quota_gb=10`、`original_retention_days=30`、`playback_retention_days=90`、`export_retention_days=7`、`upload_mode=direct`。

环境变量：`STORAGE_BACKEND`、`STORAGE_CAPACITY_DIR`（S3 同盘只读挂载；未配容量为未知）、`S3_PUBLIC_ENDPOINT`（浏览器可达 origin）、`S3_ENDPOINT`、`S3_BUCKET`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、`PRESIGN_PUT_TTL_SECONDS`、`PRESIGN_GET_TTL_SECONDS`。

## 13. 测试与验收

- 单元：`U-STOR-01~08`（BlobStore 一致性、去重、配额、校验、预签名过期、清理、中间产物、转码）。
- 集成：`I-15~17`（两段式上传、Range 播放、MinIO 不可达）。
- 安全：`SEC-11`（预签名越权篡改）。
- 验收：M1 `A1-6`；冒烟 `SM-26/27`。详见测试要求与冒烟验收文档。

## 14. 开放问题

- 多租户配额与计费：v1 单组织，按用户配额即可。
- 视频原件是否按 mime 更短留存（如 14 天）：先统一 30 天，后台可调。
- 冷归档（NAS/磁带）与合规留存：v2 评估。

## 15. M1-11 实施边界（已确认）

M1-11 交付驱动、注册表/引用表、两段式上传与绑定服务、转码与临时 WAV 生命周期、配额统计、手动清理 CLI。为保留完整外键，迁移提前创建详细设计已有的 folders/transcripts/live_sessions、system_settings、audit_logs，不提前开放业务 API。

M1-4 接入 init/content/complete 的鉴权 API 与 ffprobe 上传校验；M1-8 接入完整成员权限与播放 302；M4-7 提供统计看板，M4-9 接入定时清理与孤儿告警。M1-11 使用服务调用 + 真实 PUT/GET 验证存储能力，不将这些后续任务的页面或接口宣称验收通过。

开发 MinIO 固定官方镜像摘要，端口 59000/59001（可通过 MINIO_PORT/MINIO_CONSOLE_PORT 覆盖），私有桶 voxnote，独立持久卷。CORS 显式允许开发前端 Origin；生产使用实际前端 Origin。原始测试报告只存 .artifacts/ 或 CI artifact。
