# 依赖许可证登记

M4-15 引入前登记：jsonschema 4.25.1（MIT）校验结构化摘要，传递依赖 attrs（MIT）、jsonschema-specifications（MIT）、referencing（MIT）、rpds-py（MIT）。版本锁定在 backend/requirements.lock，发行许可随 Python 包保留。

M4-11：独立采集脚本复用下列已登记的 websockets 17.4 和系统 FFmpeg（仅子进程调用），不分发 FFmpeg 二进制或驱动。

M2-8 引入前登记：`@lucide/vue@1.90.0`（旧名 lucide-vue-next 已弃用），npm 发行元数据为 ISC，图标随包保留 Lucide / Feather 许可声明，依据 [上游许可](https://github.com/lucide-icons/lucide/blob/main/LICENSE)。二维码使用已登记的 Naive UI NQrCode。

M2-2 引入前登记：`websockets==17.4`（BSD-3-Clause），用于 Uvicorn 的 WebSocket Sans-I/O 协议实现及真实网络验收客户端；依据 [官方发行元数据](https://pypi.org/project/websockets/17.4/) 和 [上游许可](https://github.com/python-websockets/websockets/blob/main/LICENSE)。不引入额外传递依赖，安装后核对发行包许可并同步 Python TSV。

M1-7 引入前登记：cryptography 51.0.1（Apache-2.0 OR BSD-3-Clause），Fernet 用于引擎配置和任务快照加密；依据 https://github.com/pyca/cryptography/blob/main/LICENSE 。传递依赖 cffi / pycparser 沿用锁定版本，安装后核对发行包元数据。

引入前登记；实际安装后从包元数据核对并生成清单。应用代码原创，不复制同类项目代码。锁文件固定版本，升级时重新核查。

| 依赖 | 许可证 | 官方依据 |
|---|---|---|
| FastAPI / SQLAlchemy / Alembic / Pydantic / pydantic-settings | MIT | 各项目仓库 LICENSE 与发行包元数据 |
| asyncpg | Apache-2.0 | https://github.com/MagicStack/asyncpg/blob/master/LICENSE |
| Uvicorn / Starlette / httpx | BSD-3-Clause | 各发行包元数据 |
| redis-py | MIT | https://github.com/redis/redis-py/blob/master/LICENSE |
| structlog | MIT OR Apache-2.0 | https://github.com/hynek/structlog/blob/main/LICENSE-MIT |
| pytest / pytest-asyncio / pytest-cov / coverage / mypy / Ruff | MIT / Apache-2.0（coverage） | 各发行包元数据 |
| Vue / Vue Router / Pinia / axios / Naive UI / Vite / Vitest / ESLint / Prettier | MIT | 各 npm 包 license 与仓库 LICENSE |
| TypeScript | Apache-2.0 | https://github.com/microsoft/TypeScript/blob/main/LICENSE.txt |
| PostgreSQL 15 | PostgreSQL | https://www.postgresql.org/about/licence/ |
| Redis 7.2 | BSD-3-Clause | https://redis.io/legal/licenses/ |
| Python 3.11 / Node 20 | PSF-2.0 / MIT（附第三方声明） | 官方镜像及发行包许可 |

Redis 固定 7.2 系列，避免浮动 `redis:7` 切换到不同许可；数据库和开发工具是独立运行依赖。文档“只依赖 MIT/Apache 库”按所列既定技术栈执行：保留原设计的 BSD / PostgreSQL 等宽松许可组件，并明确登记。

## 实际核查结果

### M1-1 引入前登记

- `bcrypt==5.0.0`：Apache-2.0，官方依据 https://github.com/pyca/bcrypt/blob/main/LICENSE 及 https://pypi.org/project/bcrypt/ 。直接调用 pyca/bcrypt，不引入密码包装框架；哈希与校验通过线程执行，避免阻塞异步事件循环。已核对发行包元数据：5.0.0 / Apache-2.0，锁文件与 Python TSV 已同步。

### M1-11 引入前登记

- MinIO Python SDK（`minio==7.2.20`）：Apache-2.0，依据 https://github.com/minio/minio-py/blob/master/LICENSE 。通过线程调用同步 SDK，业务层保持异步流接口。
- SDK 传递依赖实际元数据核查：argon2-cffi / bindings 为 MIT，cffi 为 MIT-0，pycparser 为 BSD-3-Clause，urllib3 为 MIT，pycryptodome 为 BSD-2-Clause AND Unlicense AND MIT。版本见 Python 许可 TSV；certifi 沿用已登记 MPL-2.0，不修改源文件，分发保留许可与源码链接。
- MinIO Server：独立 S3 服务，[AGPL-3.0 与对应源码](https://github.com/minio/minio/tree/RELEASE.2025-09-07T16-13-09Z)。v0.0.1 使用[第三方镜像归档](https://github.com/Projekt-Manager-Org/minio-mirror)，固定为 `ghcr.io/projekt-manager-org/minio@sha256:a1a8bd4ac40ad7881a245bab97323e18f971e4d4cba2c2007ec1bedd21cbaba2`。已在 linux/amd64 比对原镜像 `minio/minio@sha256:14cea493d9a34af32f524e538b8346cf79f3321eff8e708c1e2960462bd8936e`，9 层 RootFS 和 Config 均一致。部署分发须保留上游许可与源码获取地址。SDK 许可与服务端许可分别登记。
- FFmpeg：使用 Debian 发行包（GPL-2.0-or-later，具体构建配置通过 `ffmpeg -buildconf` 查看），仅通过子进程调用；https://ffmpeg.org/legal.html 。开发镜像保留发行包许可，提供 Debian 对应源码包获取途径；不链接 FFmpeg 库到应用代码。

- 版本与许可逐包清单：[Python](reports/licenses-python.tsv)、[npm](reports/licenses-npm.tsv)（包含锁文件中各平台的可选依赖）。直接依赖按上表登记，实际许可以发行包 SPDX / license 字段为证据。
- 宽松许可传递依赖含 BSD、ISC、PSF，须保留相应声明。`certifi`（测试 HTTP 客户端间接依赖）与 `pathspec`（mypy 间接依赖）为 MPL-2.0：Sprint 0 在开发/测试工具中原样使用；M1-11 的 MinIO SDK 也间接使用 certifi 作为运行时证书包，不修改其源文件；分发开发镜像时应保留许可及上游源码获取地址。它们不作为产品代码复制来源。
- `pytest-asyncio` 当前锁定版为 Apache-2.0；`coverage` 为 Apache-2.0；`eslint-config-prettier` 为 MIT。
- Playwright 驱动（Apache-2.0）仅安装于临时验收目录，复用已有 Chromium 执行浏览器自测，不进入产品依赖。
- 未复制 AGPL 项目代码。M1-11 已引入独立 MinIO 服务与 FFmpeg（许可见上）；ASR、LLM、分离、字体与模型等后续依赖仍须在对应里程碑登记版本与许可。
- Node 20 容器的 `npm ci` 审计为 0 项漏洞。此项是本期快照，不替代升级时重新核查。

M1-2：PyJWT 2.15.1（MIT）从已有锁文件中的传递依赖提升为直接依赖；依据 https://github.com/jpadilla/pyjwt/blob/master/LICENSE ，版本与许可已在 Python TSV 登记。

### M1-5 引入前登记

- Celery（5.6.3，配套 kombu 5.6.2，保留既有 redis-py 5.3.1）：BSD-3-Clause，官方依据 https://github.com/celery/celery/blob/main/LICENSE 。按既定设计使用 Redis broker；新增传递依赖已逐包核对 SPDX / License 元数据及发行包 LICENSE，并同步锁文件与 Python TSV。amqp / billiard / vine / click-plugins / prompt-toolkit 为 BSD 系许可，click-didyoumean / click-repl / tzlocal / wcwidth 为 MIT，python-dateutil 为 BSD-3-Clause，tzdata 为 Apache-2.0；Celery / Kombu 为 BSD-3-Clause。broker 只使用既定 Redis；amqp 为 Kombu 自身传递依赖，不部署其他 broker。

### M1-6 引入前登记

- `faster-whisper==1.2.1`：MIT，依据 https://github.com/SYSTRAN/faster-whisper/blob/v1.2.1/LICENSE 。CTranslate2 为 MIT，内置 Silero VAD 为 MIT；ONNX Runtime 为 MIT，tokenizers / huggingface-hub 为 Apache-2.0。安装后逐包核对传递依赖、版本和发行包许可，并同步 Python TSV。
- PyAV：BSD-3-Clause，依据 https://github.com/PyAV-Org/PyAV/blob/main/LICENSE.txt ；实际 18.1.1 Linux wheel 的 libavcodec_license 返回「LGPL version 3 or later」，构建参数与返回值已存核查记录。须保留 FFmpeg 第三方声明和对应上游源码获取方式，不将其许可等同于 Python 包本身。
- 本机真实验证拟用 `Systran/faster-whisper-tiny`（MIT），依据 https://huggingface.co/Systran/faster-whisper-tiny 。生产默认 large-v3 权重许可依据 https://huggingface.co/Systran/faster-whisper-large-v3 。模型只进入忽略的本地验收目录或模型卷，不提交权重和音频产物；无模型时不自动联网下载，也不静默回退 mock。
- 实际安装核对：新增 17 包，具体版本见 Python TSV；既有锁定版本未变。filelock / truststore / PyYAML 为 MIT，fsspec / httpx2 / httpcore2 / protobuf 为 BSD-3-Clause，hf-xet / flatbuffers 为 Apache-2.0。tqdm 为 MPL-2.0 AND MIT，原样使用并保留许可与源码链接；numpy 自身 BSD-3-Clause，wheel 内含 OpenBLAS、GCC runtime exception、libquadmath 等声明，随 wheel 保留全部第三方许可（https://github.com/numpy/numpy/blob/main/LICENSE.txt）。PyAV 的 FFmpeg 分发说明见 https://pyav.org/docs/stable/overview/installation.html ，ONNX Runtime 的 ThirdPartyNotices.txt 随发行包保留。原始核查记录位于忽略目录 .artifacts/m1-6/dependency-metadata.log。

M1-9 引入 `hash-wasm==4.13.0`（MIT，[上游许可证](https://github.com/Daninet/hash-wasm/blob/master/LICENSE)）；安装前通过 npm 官方元数据核对版本/许可证/仓库。用于浏览器逐块计算上传文件 SHA-256，避免 2GB 文件整份读入内存，只调用原包 API。初次登记命令路径错误，已立即补齐本记录。

M3-7：导出依赖在安装前通过 pip dry-run 和 wheel 许可文件核对，锁定见 reports/licenses-python.tsv。python-docx (MIT)、WeasyPrint 与 Jinja2 (BSD) 用于 Word、PDF 排版；Pyphen 原样使用，保留其三许可及内置字典的独立声明。Debian 运行库 Pango (LGPL)、HarfBuzz (MIT 系列)、Noto CJK 字体 (OFL) 以系统包安装，保留各包版权文件。

M4-1：可选分离环境使用 [pyannote.audio 3.3.2](https://pypi.org/project/pyannote.audio/3.3.2/)（MIT），PyTorch/torchaudio（BSD 类），与主环境隔离。模型按 [speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1) 和 segmentation-3.0 各自的访问条件单独准备，不随仓库分发。本机未安装此可选环境，打包前需复核实际传递依赖和权重许可。M4-3 使用已登记的 httpx，无新增 SDK。

M4-5：npm 元数据核验 marked 16.4.2（MIT）与 DOMPurify 3.5.1（MPL-2.0 或 Apache-2.0，使用 Apache-2.0），用于摘要 Markdown 转换和展示前清洗。
