# 依赖许可证登记（Sprint 0）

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

- 版本与许可逐包清单：[Python](reports/licenses-python.tsv)、[npm](reports/licenses-npm.tsv)（包含锁文件中各平台的可选依赖）。直接依赖按上表登记，实际许可以发行包 SPDX / license 字段为证据。
- 宽松许可传递依赖含 BSD、ISC、PSF，须保留相应声明。`certifi`（测试 HTTP 客户端间接依赖）与 `pathspec`（mypy 间接依赖）为 MPL-2.0：本期仅在开发/测试工具中原样使用，不修改其源文件；分发开发镜像时应保留许可及上游源码获取地址。它们不作为产品代码复制来源。
- `pytest-asyncio` 当前锁定版为 Apache-2.0；`coverage` 为 Apache-2.0；`eslint-config-prettier` 为 MIT。
- Playwright 驱动（Apache-2.0）仅安装于临时验收目录，复用已有 Chromium 执行浏览器自测，不进入产品依赖。
- 未引入 AGPL 项目代码与模型。ASR、LLM、分离、FFmpeg、字体等后续依赖尚未安装，须在对应里程碑单独登记版本与许可。
- Node 20 容器的 `npm ci` 审计为 0 项漏洞。此项是本期快照，不替代升级时重新核查。
