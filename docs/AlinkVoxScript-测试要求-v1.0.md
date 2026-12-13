# AlinkVoxScript（声笺）· 测试要求 v1.0

> 配套文档：系统设计、详细设计、开发计划。
> 目标：让每个里程碑的交付物可验证、可回归，把「能演示」升级为「有证据」。

---

## 1. 测试原则

1. **风险驱动**：权限、实时管线、版本/锁、数据留存四块是最高风险区，测试投入按此排序。
2. **测试金字塔**：单元 > 集成 > E2E，比例约 6:3:1；E2E 只覆盖关键用户旅程，不做穷举。
3. **确定性**：所有自动化测试使用 `mock_asr` / `mock_llm` 引擎与合成音频，毫秒级可复现；真实模型测试单列为手动/夜间任务。
4. **可回归**：每个缺陷修复必须附回归用例；测试套件在 CI 上可独立运行。

---

## 2. 测试分层与工具

| 层级 | 范围 | 工具 | 运行时机 |
|---|---|---|---|
| 单元测试 | services、asr/llm 适配层、伪流式算法、权限判定、导出渲染 | pytest + pytest-asyncio + coverage.py | 每次 push / PR |
| 集成测试 | API + PostgreSQL + Redis（容器） | pytest + httpx.AsyncClient + testcontainers | 每次 push / PR |
| WS 集成 | 采集→管线→广播（mock 引擎、合成 PCM） | pytest-asyncio + 本地 uvicorn + redis 容器 | PR（核心用例）/ 每日全量 |
| 前端单元 | 工具函数、组合式函数（跟随滚动逻辑等） | Vitest | 每次 push（frontend 目录变更时） |
| E2E | 登录→上传→详情；实时采集→观众端；编辑→版本→导出 | Playwright + docker compose | main 分支 / 每日 |
| 性能 | WS 扇出、接口并发、上传吞吐 | locust（HTTP + WS） | 里程碑结束手动执行 |
| 识别质量 | WER / 分离准确率 | 本地脚本 + 评测集 | 里程碑结束 / 引擎变更时 |

---

## 3. 覆盖率与质量门槛

| 对象 | 门槛 |
|---|---|
| 后端整体行覆盖率 | ≥ 70% |
| 关键模块（权限、实时管线、版本锁、留存、存储） | ≥ 85% |
| 前端关键组合式函数 | ≥ 70% |
| PR 门禁 | lint + typecheck + 单测 + 核心集成用例全绿；覆盖率达门槛 |
| 禁止行为 | 无断言测试、只测 happy path 的模块、跳过用例长期挂 `skip` |

覆盖率报告作为 CI artifact 存档；throttle：`--cov-fail-under=70`。

---

## 4. 测试环境与数据

### 4.1 环境

- **CI**：GitHub Actions（ubuntu-latest，无 GPU）。集成测试用 testcontainers 起 PostgreSQL 15 + Redis 7；存储相关用例优先使用 MinIO testcontainer（或 local 驱动）；ASR/LLM 一律 mock。
- **本地**：docker compose dev 服务 + 本机 Python/Node；真实模型测试需 GPU 机器（夜间或手动）。
- **验收环境**：GPU 服务器 + 平板 + USB 麦克风（见验收文档）。

### 4.2 测试数据（`backend/tests/fixtures/`）

```
fixtures/
├── audio/
│   ├── zh_short_5s.wav        # 中文 5 秒（固定测试句）
│   ├── en_short_5s.wav        # 英文 5 秒
│   ├── two_speakers_30s.wav   # 双人对话 30 秒（分离测试）
│   └── silence_3s.wav         # 纯静音（VAD 边界）
├── pcm/                        # 由脚本生成的原始 PCM（测试帧切片用）
├── expected/
│   ├── zh_short.txt            # 期望转写文本（WER 用）
│   └── two_speakers.json       # 期望说话人区间（DER 用）
└── conftest 数据工厂：mock ASR 按音频内容返回固定文本
```

- **合成 PCM 生成器**：`tests/utils/pcm.py` 提供 `make_speech_like(ms)`（正弦调制+噪声）与 `make_silence(ms)`，用于不依赖真实语音的 VAD/切分测试。
- `mock_asr` 引擎行为：输入包含静音→返回空；包含指定标记→返回对应固定文本；可配置延迟（模拟推理耗时）；可选强制 revise。

---

## 5. 单元测试清单（按模块）

### 5.1 鉴权与权限

| 编号 | 用例 | 期望 |
|---|---|---|
| U-AUTH-01 | 密码正确登录 | 返回双 token，user 信息正确 |
| U-AUTH-02 | 密码错误 5 次 | 第 6 次 429，写入审计 |
| U-AUTH-03 | 过期 access | 401 AUTH_TOKEN_INVALID |
| U-AUTH-04 | refresh 轮换后旧 token 再用 | 401 AUTH_TOKEN_REVOKED，该用户全部 refresh 吊销 |
| U-AUTH-05 | must_change_password 未改密访问业务接口 | 403 MUST_CHANGE_PASSWORD |
| U-AUTH-06 | bcrypt 随机盐、UTF-8 72 字节边界、错误/损坏哈希 | 正确往返、不截断、非法输入不泄露明文；哈希/校验不阻塞事件循环 |
| U-AUTH-07 | 管理员 CLI 种子（含并发、重复执行、名称冲突） | 仅创建一次；不重置活动管理员，不提权普通用户，不启用禁用账号 |
| U-AUTH-08 | 管理员种子与凭据校验、CLI 标准输入 | 真库可验证凭据，首登标志保留；命令输出/错误不含密码或哈希 |
| U-AUTH-09 | 退出、改密与实时禁用 | 退出立即使双 token 无效；改密保留当前会话并吊销其他会话；禁用后登录/刷新/访问均 403 |
| U-AUTH-10 | 并发刷新/限流、窗口到期、IP 隔离 | 同一 refresh 一次成功后复用吊销全部；六次并发错误仅五次 401 一次 429；成功清零，窗口到期恢复，不信任 X-Forwarded-For |
| U-ADMIN-01 | 管理端点鉴权、自我保护 | 四个端点均拒绝匿名/普通用户/未改密用户；不能禁用或降级自己 |
| U-ADMIN-02 | 用户创建与重复用户名 | 指定/生成初始密码可登录且强制改密；并发重名仅创建一次，409 不覆盖；列表不返回密码/哈希 |
| U-ADMIN-03 | 分页/筛选/字段验证 | 稳定分页；名称/状态筛选；通配字符按字面匹配；非法/空/额外变更拒绝；目标不存在 404 |
| U-ADMIN-04 | 禁用/启用、角色变更、重置密码 | 旧会话立即吊销，启用不恢复旧会话；重置后原密码无效且强制改密；管理员相互操作无死锁 |
| U-ADMIN-05 | 用户管理事务与审计 | actor/target 正确；失败回滚账号及会话变更，不留下成功审计；密码/哈希不进入审计或错误 |
| U-PERM-01~12 | 权限矩阵 12 个格子逐一生效（owner/edit/view/其他/admin） | 与详细设计 §11 一致 |
| U-PERM-13 | 非成员访问他人转写 | 404（不泄露存在性） |

### 5.2 伪流式管线

| 编号 | 用例 | 期望 |
|---|---|---|
| U-LIVE-01 | 连续语音 3s + 静音 600ms | 触发 final，切分点正确 |
| U-LIVE-02 | 语音持续 12s 无静音 | 强制切分一次（MAX_SEGMENT_MS） |
| U-LIVE-03 | 语音 800ms + 静音 | 不切分（MIN_SEGMENT_MS） |
| U-LIVE-04 | partial 节流 2s | 2s 内不重复调度；inflight=1 |
| U-LIVE-05 | final 后回填相似度 <0.95 | 发 revise 且段落 updated |
| U-LIVE-06 | 相似度 ≥0.95 | 不发 revise |
| U-LIVE-07 | 同一段二次 revise 尝试 | 被拒（REVISE_MAX_PER_SEG=1） |
| U-LIVE-08 | seq 单调递增、seg_id 规则 `f-{seq}` / `u-{n}` | 符合契约 |
| U-LIVE-09 | 帧长异常（10ms/40ms 混合） | 缓冲拼接正确 |
| U-LIVE-10 | 尾段 flush | stop 时剩余语音生成 final |
| U-LIVE-11 | LocalAgreement：两次解码公共前缀 ≥ 最小确认长度 | 确认前缀以 `final`（累计文本）发出，缓冲正确裁剪 |
| U-LIVE-12 | 公共前缀不足最小确认长度 | 仅 `partial`，不确认 |
| U-LIVE-13 | 未确认缓冲达上限（15s） | 强制确认，零丢字 |
| U-LIVE-14 | 策略 A/B 跑同一音频 | 事件序列均满足协议不变式（seq 单调、seg_id 覆盖、文本不重复） |

M2-1～3 自动化位置：`test_live_sessions.py`（状态机/权限/并发/快照/恢复）、`test_live_capture.py`（真实 Uvicorn 网络协议）、`test_live_runtime.py`（计时竞态/恢复重试）、`test_live_buffer.py`（PCM 拼接/ring）、`test_live_vad.py`（U-LIVE-01/02/03/09、真实 Silero 循环结果、切分上限/flush 基础）。静音切分的 MIN 按有效语音累计，U-LIVE-03 不把静音计入最小语音时长。U-LIVE-10 本阶段只验证音频尾段 flush 原语，真实 final 随 M2-7 验收；U-LIVE-04～08/11～14 随识别/回填/策略任务验收。

CI 对 `api/live.py`、`api/capture.py` 及 `services/live/{sessions,capture,buffer,vad}.py` 分别执行 ≥85% 覆盖门槛。默认 30s 真实等待用例标 slow，可额外运行 `pytest tests/test_live_capture.py -m slow -q`（25s 重连成功、31s 超时失败）；CI 日常用短计时覆盖相同分支，避免增加每次推送等待。

### 5.3 版本与编辑

| 编号 | 用例 | 期望 |
|---|---|---|
| U-VER-01 | 批量编辑保存 | 快照生成、current_version+1 |
| U-VER-02 | base_version 落后 | 409 VERSION_CONFLICT |
| U-VER-03 | 锁定后编辑 | 423 VERSION_LOCKED |
| U-VER-04 | 解锁 | 新版本号、内容不变 |
| U-VER-05 | 恢复旧版本 | 工作副本=快照内容、生成新版本、历史保留 |
| U-VER-06 | 快照 JSON 结构 | 含 segments/speakers/locked |

### 5.4 其余模块

| 编号 | 用例 | 期望 |
|---|---|---|
| U-FILE-01 | 扩展名伪装（.mp3 实为文本） | ffprobe 拒绝 → 415 |
| U-FILE-02 | 上传超限 | 413 |
| U-FILE-04 | 上传 HTTP 的鉴权、所有者隔离、超时与代理流 | 匿名 / 未改密 / 禁用拒绝，他人 ID 同不存在 404；过期 409；代理实际超量 413 |
| U-FILE-05 | 同快照探测、时长限制与容器白名单 | 十种白名单格式成功；无音轨视频 / 伪装 / 外部播放列表 415；时长超限 413，限制时无法判定时长 415 |
| U-FILE-06 | HTTP 幂等、并发配额 / 去重与提交失败重试 | 同上传不重复增引用；不同上传同 owner 去重；配额并发不穿透；失败回滚后可重试 |
| U-FILE-03 | 归一化失败 | job failed + 错误码，转写 failed |
| U-EXP-01 | md/docx 渲染含/不含时间戳 | 生成内容符合选项 |
| U-EXP-02 | 文件名 sanitize | 去除非法字符 |
| U-EXP-03 | 下载 token 过期 | 401 |
| U-RET-01 | 到期音频清理 | 文件删除、audio_expires_at 处理、审计记录 |
| U-SUM-01 | 模板渲染变量替换 | 段落拼装格式正确 |
| U-SUM-02 | 触发策略优先级（用户覆盖 > 全局） | 解析正确 |
| U-SUM-03 | 结构化输出通过 Schema 校验 | todos/decisions/people 字段完整、合法 |
| U-SUM-04 | LLM 返回非法 JSON | 重试 1 次后置 failed，不污染 content_md |
| U-JOB-01 | 任务重试 1 次后失败 / 恢复成功 | 真实 Redis / Celery 两次执行；failed 的 error 为安全码，恢复后 done / progress=100；生产默认退避 60s |
| U-JOB-02 | 任务查询 / 取消的鉴权与隔离 | 匿名 / 未改密拒绝；他人、未知、已删除资源及未实现类型 404；终态取消 409 |
| U-JOB-03 | 重复投递、取消与崩溃重投 | 同一 job 单次执行；终态不重跑；running 可恢复；取消后不再更新进度 / done，处理器被停止 |
| U-JOB-04 | 受管原件归一化与生命周期 | 有效引用 / owner 检查、真实 mono16k PCM、原件大小 / 哈希完整性、解码失败直达 MEDIA_DECODE_FAILED；临时源始终删、WAV 成功即删 / 失败保留24h |
| U-FOLD-01 | 非空文件夹删除 | 409 FOLDER_NOT_EMPTY |
| U-ENG-01 | 引擎配置加解密往返 | 明文不落库、masked 展示 |
| U-ASR-01 | mock 按 PCM 标记、静音、延迟与上下文修正 | 确定文本 / 时间戳；静音为空，取消不阻塞事件循环；结果不可变 |
| U-ASR-02 | 本地适配器延迟加载、参数与时间戳转换 | 模型仅加载一次；显式语言 / prompt、VAD、beam=5、30s 窗口；边界和分数合法 |
| U-ASR-03 | 输入、能力与模型故障 | 非归一化 / 截断 WAV 拒绝，未知语言 / diarize 拒绝；缺模型 / tokenizer、推理失败安全报错，不自动联网或回退 mock |
| U-ASR-04 | 原生推理线程与取消 | 事件循环可响应，进程内调用串行；取消等待原生调用释放后退出，不提前删除 WAV |
| U-ASR-05 | 真实 Redis worker 调用 mock 适配器 | 受管原件→归一化→mock→done / progress=100，结果符合 PCM 标记，成功 WAV 删除；段落入库归 M1-7 |

M1-6 真实模型独立运行 `PYTHONPATH=. python tests/manual/asr_smoke.py --audio <本机语音> --model <本地模型目录名> --language zh --expect <已知短语>`；不纳入 CI，不用 stub 验收真模型。无 GPU 时可先用 tiny / CPU int8 验证加载与识别，必须分别记录模型、设备、样本、耗时和结果；large-v3 / CUDA 的性能和质量仍在 M1 里程碑验收。

### 5.5 ASR 推理服务（M4）

| 编号 | 用例 | 期望 |
|---|---|---|
| U-ASV-01 | `/v1/transcribe` 正常请求（mock 模型） | 返回文本/时间戳，参数透传正确 |
| U-ASV-02 | 非法参数（空音频/未知语言） | 422，错误码明确 |
| U-ASV-03 | 空闲卸载：缩短超时→模型卸载→再次请求 | 自动加载成功，首请求延迟可接受 |
| U-ASV-04 | 服务停止后 backend 发起任务 | ENGINE_UNAVAILABLE，任务 failed 可重试 |

### 5.6 存储与文件（M1）

| 编号 | 用例 | 期望 |
|---|---|---|
| U-STOR-01 | BlobStore local 与 s3 实现同一批操作 | put/get/range/delete 行为一致 |
| U-STOR-02 | 同 owner 相同 sha256 重复上传，含并发/complete 重试 | 对象复用；不同 upload_id 各增一次引用，相同 upload_id 不重复增加；不跨 owner 去重 |
| U-STOR-03 | 配额超限 init | 413 STORAGE_QUOTA_EXCEEDED |
| U-STOR-04 | complete 时大小/哈希不符 | 409 UPLOAD_INCOMPLETE |
| U-STOR-05 | 预签名 GET 过期 | 对象存储拒绝（403/401） |
| U-STOR-06 | 多引用独立到期与反复清理、删除失败重试 | 每条引用只释放一次；最后一条释放才删除对象并置 deleted；后续引用、播放与文本不受影响 |
| U-STOR-07 | 中间 WAV 生命周期 | 任务成功即删；失败保留 24h |
| U-STOR-08 | 播放音频转码 | m4a 48kbps、ffprobe 可解析、时长与源一致 |

---

## 6. 集成测试清单

| 编号 | 场景 | 断言 |
|---|---|---|
| I-1 | 上传→job→mock 识别→分段入库 | 202→poll 进度→done；段落数/文本符合 mock |
| I-2 | 首登改密→访问业务接口 | 改密前 403，改密后 200 |
| I-3 | 成员分享：owner 添加 view/edit→成员访问 | view 可读不可写；edit 可写 |
| I-4 | 两人并发编辑同一段 | 后到者 409 |
| I-5 | 实时 WS：采集端推合成 PCM → 观众 WS 收事件 | 事件顺序 session_state→backlog→partial→final；seq 连续 |
| I-6 | 观众断线重连（since_seq） | 补拉无重复、无遗漏 |
| I-7 | 退出登录后 access 仍可用？ | 否（吊销/过期机制） |
| I-8 | 管理后台：创建引擎→切换默认→新任务使用新引擎 | 任务 engine_id 变更生效（mock 记录调用） |
| I-9 | 会话 stop→finalize | transcript done、音频存在（save_audio=true）、已归档 folder |
| I-10 | 导出任务全链路 | 生成文件可下载、内容正确 |
| I-11 | 留存清理 dry-run + 实际执行 | 仅过期对象被清理 |
| I-12 | 审计：关键动作（登录失败/分享/锁定/引擎变更） | audit_logs 有对应记录，含 actor/ip |
| I-13 | 文件转写经独立 ASR 服务（mock 服务容器） | 链路贯通、参数透传正确 |
| I-14 | ASR 服务挂掉后发起转写 | 任务 failed（ENGINE_UNAVAILABLE），重试 1 次后仍失败则终止 |
| I-15 | 两段式上传（init→PUT→complete）→创建转写 | 链路贯通；files 记录正确（原件/播放各一条） |
| I-16 | 播放端点 302 预签名 + Range 请求 | 206 局部内容，拖动可用 |
| I-17 | MinIO 不可达时上传/转写 | 失败 STORAGE_BACKEND_UNAVAILABLE，可重试 |

---

## 7. E2E 用例（Playwright）

| 编号 | 旅程 | 断言 |
|---|---|---|
| E2E-1 | 管理员建号→用户首登改密→登录工作台 | 成功进入列表页 |
| E2E-2 | 上传 5s 音频→详情页出稿→点段落跳转播放 | 高亮与播放位置一致 |
| E2E-3 | 编辑文本→保存→版本列表出现新版本→恢复 | 内容回退且版本递增 |
| E2E-4 | 分享给成员→成员登录→只读打开 | 编辑按钮不可用 |
| E2E-5 | 导出 docx→下载 | 文件非空、文件名合规 |
| E2E-6 | 实时：host 用模拟音频（Chrome fake mic）开会话→观众页加入 | 观众端出现 final 文本 |
| E2E-7 | 观众页「暂停跟随」→继续收到文本→「回到底部」 | 暂停期间视图不动、数据未丢、恢复后到达最新 |
| E2E-8 | 会话结束→出现归档记录 | 详情可打开并回放 |
| E2E-9 | 观众页多视口：iPad(1024×768/竖屏)、手机(375×667、390×844) 仿真下加入会话 | 布局无横向滚动，字号可调，触控目标 ≥44px，字幕正常滚动 |
| E2E-10 | 观众页切后台/断网：模拟页面隐藏 30s 后恢复 | 自动重连并按 since_seq 补齐，无重复无遗漏 |
| E2E-11 | WS 被阻断（路由拦截）| 自动降级为 3s 轮询，文本仍可接收 |

### 7.1 观众端真机兼容矩阵（M2 验收前手动执行）

| 终端 | 浏览器 | 检查项 |
|---|---|---|
| iPad | Safari 15+ | 滚动跟随、暂停回溯、常亮（静音视频保活）、横竖屏 |
| Android 平板/手机 | Chrome/Edge 90+ | 同上，Wake Lock 生效 |
| iPhone | Safari 15+ | 安全区适配、切后台恢复补拉 |
| 手机/平板 | 微信内置浏览器 | 扫码进入（内网域名+受信证书）、字幕滚动、WS 连通 |

不在支持范围：IE、老版本 Android WebView（需明示提示页）。

> E2E-6 使用 Chromium 的 `--use-fake-device-for-media-stream` 注入测试音频文件，避免依赖真实麦克风。

---

## 8. 实时专项测试

### 8.1 延迟

- 埋点：采集帧入站时间 T1、final 广播时间 T2；每个会话统计 p50/p95。
- 目标：partial p95 ≤ 3s；final p95 ≤ 4s（单观众、局域网）。
- 方法：`tests/perf/latency.py` 推入预生成 PCM，收集事件时间戳出报告。

### 8.2 扇出与稳定性

- locust WS 模式：1 采集端 + 30 观众，持续 10 分钟；断言：事件到达率 100%、顺序不乱、无内存泄漏（容器 RSS 增长 < 10%）。
- 弱网模拟：观众端断线 3 次（每次 10s），重连后补拉完整、无重复。
- 采集端断线 25s（宽限内）重连：音频连续、seq 连续；断线 35s：会话转 failed 或要求重开（按实现记录行为）。

### 8.3 回填正确性

M2-4～6 覆盖 U-LIVE-04～08、I-5、I-6 和 SEC-9：`test_live_pipeline.py` 验证节流、迟到结果、上下文、入库顺序和过载；`test_live_revise.py` 验证纠正、阈值等号和单次保护；`test_live_viewer.py` 用本地 Uvicorn、PostgreSQL、Redis 验证多观众一致、分页、心跳、只读、重连和背压。带模型的手动复验见 backend/README.md。CI 对 pipeline、revise、events 和观众 WS 分别执行 ≥85% 行覆盖率门槛。

- 构造用例：前段识别文本含已知错误，后续上下文应纠正 → 断言 revise 事件与最终文本一致。
- 观众端 UI：revise 高亮过渡不引起滚动跳变（E2E-7 扩展断言）。

### 8.4 流式策略对比实验（M2 验收项）

- 样本：中文 5 分钟、中英混合 3 分钟各一段；GPU 单会话。
- 对比维度：partial 延迟 p95、final 延迟 p95、WER、`revise` 次数、确认文本稳定度（同一段内 final 覆盖变化的次数）。
- 产出：`docs/reports/strategy-comparison.md`（策略 / 指标表 / 结论 / 默认策略决定），默认值写入 `system_settings.streaming_strategy`。

---

## 9. 识别质量评测（参考指标，非 CI 门禁）

| 指标 | 集 | 目标 |
|---|---|---|
| WER（中文普通话，安静环境） | 5 段 × 5 分钟 | ≤ 10% |
| WER（中英混合） | 2 段 × 5 分钟 | ≤ 15% |
| WER（英文） | 2 段 | ≤ 15% |
| 说话人归属准确率（双人对话） | 30 分钟 | ≥ 85% 段落归属正确 |
| DERR（分离） | 同上 | ≤ 20% |

评测脚本 `tests/eval/wer.py`：输出逐段 diff、WER、归属混淆矩阵，结果归档到 `docs/reports/`。

---

## 10. 安全测试要求

| 编号 | 用例 | 期望 |
|---|---|---|
| SEC-1 | 水平越权：用户 A 猜测用户 B 的 transcript id | 404/403，无内容泄露 |
| SEC-2 | 垂直越权：普通用户调 admin 接口 | 403 |
| SEC-3 | access/refresh 伪造与篡改 | 401 |
| SEC-4 | 上传路径穿越/双扩展名 | 落盘名为服务端生成 UUID，无路径注入 |
| SEC-5 | 登录暴力破解 | 限流生效 |
| SEC-6 | 密钥泄露检查：日志中不出现密码/API Key/采集令牌明文 | grep 断言 |
| SEC-7 | 引擎配置加密 | 数据库中不可读明文 |
| SEC-8 | 导出下载链接伪造 | 签名校验失败 401 |
| SEC-9 | WS 未认证连接 | 关闭码 4001/4401 |
| SEC-10 | XSS：转写文本包含 `<script>` | 前端渲染转义（纯文本展示） |
| SEC-11 | 预签名 URL 篡改对象路径 | 签名失败/403，不能越权写入或读取 |

---

## 11. CI 流水线

```yaml
on: [push, pull_request]
jobs:
  backend:
    - ruff check + ruff format --check
    - mypy app
    - pytest -m "not gpu and not slow" --cov=app --cov-fail-under=70
    - 集成用例（testcontainers PG/Redis/MinIO）
  frontend:
    - eslint + vue-tsc
    - vitest run
  e2e:        # main 分支
    - docker compose -f deploy/docker-compose.test.yml up -d
    - playwright test
  artifacts:
    - coverage 报告、测试报告（junit xml）、E2E 截图/录屏
```

缓存：pip、npm、模型不缓存（CI 用 mock）。

---

## 12. 缺陷管理

| 级别 | 定义 | 处理要求 |
|---|---|---|
| S1 阻断 | 数据丢失/越权/服务不可用/实时链路整体不可用 | 立即修复，当日回归，阻断发布 |
| S2 严重 | 核心流程失败（上传不能完成、观众不同步）、可复现错误结果 | 里程碑内修复 |
| S3 一般 | 边界场景、体验问题、性能劣化 < 目标 20% | 排入下个里程碑 |
| S4 建议 | 文案/样式 | 择机 |

每个缺陷记录：复现步骤、环境、期望/实际、日志与 job id；修复提交必须引用缺陷编号。

---

## 13. 测试完成定义（DoD）

一个任务/里程碑视为「测试完成」需同时满足：

1. 新增功能有对应的单元或集成用例，且用例名称可读（中文/英文均可）；
2. 相关模块覆盖率达到门槛；
3. 冒烟清单中涉及该功能的项目全部通过；
4. 缺陷清单中 S1/S2 清零；
5. 测试证据（报告、截图、日志）归档在 PR 或里程碑报告中。

M1-11 按存储设计 §15 验证服务层与真实驱动，I-15 的创建转写 HTTP 链路、I-16 的权限校验及 302 和 SM-26/27 页面流程随 M1-4/8/9、M4-7 联调；不得以服务测试代替其完整验收。

### M1-7～10 已实现回归

| 编号 | 入口 | 验证 |
|---|---|---|
| I-PIPE-01 | test_transcription_pipeline.py | 加密快照、上传引用消费、真实 Redis 生产发布/执行、段落/播放/用量/终态原子提交、进度、重试/取消、重复消息及最终事务故障回滚 |
| I-ENGINE-01 | test_engines.py | seed CLI 幂等、不覆盖既有默认、密钥/DB/配置错误脱敏、无效密文/结构拒绝 |
| I-READ-01 | test_transcripts.py | owner→edit/view→隐藏、管理员不越权、撤销/软删即时生效、递归文件夹归属、稳定分页/字面搜索、local/S3 302→Range 206、独立引用到期 |
| I-AUDIT-01 | test_audit.py | 登录/创建记录、成功业务同事务、错误无成功日志、IP/UA 规范化、无正文/密码/token；用户管理沿用既有集成测试 |
| UI-M1-01 | frontend/src/**/*.test.ts | 分块 SHA-256、取消/上传顺序/令牌边界、旧请求不回填、分页段落及时间边界/重叠高亮、会话刷新和守卫 |
| B-M1-01 | frontend/e2e/m1.mjs | 真实改密→上传→tiny CPU 出稿→点段/拖动联动；以接口 start_ms 验证 <200ms，不以界面整秒文本代替；Range、刷新、隔离与移动端 |
| P-M1-01 | tests/manual/test_pipeline_benchmark.py | 显式离线模型与公开音频生成 600 秒输入，完整管线 <1800 秒；普通 CI 跳过，无下载。中文 large-v3/GPU 另验 |

后端整体覆盖率门槛仍 ≥70%；CI 新增转写/读取权限/审计/快照/发布模块各 ≥85%，与已有存储、会话、任务、ASR 适配器门槛一并执行。原始日志和覆盖率 XML 留在忽略目录，验收摘要见 reports/m1-final.md。

M2-7～10：`test_live_finalize.py` 覆盖 U-LIVE-10、保存/不保存、空会话、转码失败、归档回放和用量幂等；`test_live_viewer.py` 检查未鉴权拒绝、双标签页审计节流和稿件隔离。前端 Vitest 覆盖采样/尾帧、补拉/修订/去重和首登跳转；浏览器演练见 reports/m2-10.md。

M2-11～12：`backend/tests/test_live_agreement.py` 覆盖 U-LIVE-11～14、15s 跨块边界、帧时间索引、百分位和 WER；迁移往返断言默认设置，前端 store 检查旧响应与累计字幕覆盖。单观众实速脚本 `backend/tests/perf/latency.py` 和词错误率脚本 `backend/tests/eval/wer.py` 的运行步骤见 backend/README.md。报告分开列末帧、首帧及观众接收，CPU 英文循环样本不替代 §8.4 的 GPU 双样本。

M3-1～3：test_versions.py 覆盖 U-VER-01～06、并发冲突、整批回滚与锁定快照留存；test_members.py 覆盖 I-3、权限提升撤销与分享审计。frontend/e2e/collaboration.mjs 验证 E2E-4 和同段冲突重试。

M3-4～6：test_organization.py 覆盖 U-FOLD-01、成环、跨账号移动、递归、共享稿个人标签隔离、中文标题与段落、特殊字符和筛选组合。浏览器脚本 frontend/e2e/organization.mjs 验证 SM-12。

M3-7～8：`tests/test_exports.py` 对应 U-EXP-01～03、SEC-8、I-10，覆盖渲染开关、命名、签名换新及过期、撤权、下载和取消。`frontend/e2e/exports.mjs` 对应 E2E-3、E2E-5，复验方法见 reports/m3-8.md。

M4-1～3：test_diarization、test_transcription_pipeline 验证区间对齐与入库；test_versions、frontend/e2e/speakers.mjs 验证编辑权限与联动展示；test_llm 验证 mock 生成和两种 HTTP 协议，详见 reports/m4-3.md。

M4-4～6：test_summaries.py 覆盖 U-SUM-01/02、I-8、任务快照、权限、失败隔离、引擎密钥与切换。浏览器复验见 reports/m4-6.md。

M4-7～9：test_admin_reports.py 覆盖统计、鉴权与设置生效；test_maintenance.py 配合 test_storage.py 覆盖 U-RET-01、I-11、按引用清理、重复演练和孤儿告警。管理端浏览器脚本 frontend/e2e/admin.mjs。
