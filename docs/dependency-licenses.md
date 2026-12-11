# 依赖许可证登记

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
- MinIO Server：设计指定的独立 S3 服务，AGPL-3.0，依据 https://github.com/minio/minio/blob/master/LICENSE 。仅运行官方镜像，不复制或修改其源代码；部署分发须保留上游许可与源码获取地址。SDK 许可与服务端许可分别登记。
- FFmpeg：使用 Debian 发行包（GPL-2.0-or-later，具体构建配置通过 `ffmpeg -buildconf` 查看），仅通过子进程调用；https://ffmpeg.org/legal.html 。开发镜像保留发行包许可，提供 Debian 对应源码包获取途径；不链接 FFmpeg 库到应用代码。

- 版本与许可逐包清单：[Python](reports/licenses-python.tsv)、[npm](reports/licenses-npm.tsv)（包含锁文件中各平台的可选依赖）。直接依赖按上表登记，实际许可以发行包 SPDX / license 字段为证据。
- 宽松许可传递依赖含 BSD、ISC、PSF，须保留相应声明。`certifi`（测试 HTTP 客户端间接依赖）与 `pathspec`（mypy 间接依赖）为 MPL-2.0：Sprint 0 在开发/测试工具中原样使用；M1-11 的 MinIO SDK 也间接使用 certifi 作为运行时证书包，不修改其源文件；分发开发镜像时应保留许可及上游源码获取地址。它们不作为产品代码复制来源。
- `pytest-asyncio` 当前锁定版为 Apache-2.0；`coverage` 为 Apache-2.0；`eslint-config-prettier` 为 MIT。
- Playwright 驱动（Apache-2.0）仅安装于临时验收目录，复用已有 Chromium 执行浏览器自测，不进入产品依赖。
- 未复制 AGPL 项目代码。M1-11 已引入独立 MinIO 服务与 FFmpeg（许可见上）；ASR、LLM、分离、字体与模型等后续依赖仍须在对应里程碑登记版本与许可。
- Node 20 容器的 `npm ci` 审计为 0 项漏洞。此项是本期快照，不替代升级时重新核查。
