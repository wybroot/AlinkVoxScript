# Sprint 0 自测与交付记录

日期：2026-12-11。执行：编码 agent。本地 Docker Compose；Python 3.11.18、Node 20.20.2、PostgreSQL 15、Redis 7.2、Chromium 153。无 GPU、无模型。

开发计划 §3.1 的 Sprint 0 表使用“交付物”列，本期按各项交付物与出口标准验收；M1 及之后的功能不计入本期。

| 任务 | 自测方式 | 结果 |
|---|---|---|
| S0-1 目录骨架 | 检查 backend/frontend/agent/deploy/docs 与各端 README、设计所列模块目录 | 通过 |
| S0-2 开发 Compose | `config --quiet`、`up -d --wait postgres redis`、`pg_isready`、`redis-cli ping` | 通过：accepting connections / PONG；命名卷持久化 |
| S0-3 后端骨架 | Ruff、严格 mypy、配置/错误封套/未知异常脱敏/trace id/健康探测失败单测 | 通过：5 个单测；真实健康探测另有集成用例 |
| S0-4 首迁移 | `alembic upgrade head`、`alembic check`；独立库升级→插入与默认值→唯一/角色/状态约束→回退→再升级 | 通过：模型与 DDL 无差异，测试库自动清理 |
| S0-5 前端骨架 | ESLint、Prettier、vue-tsc、Vitest、Node 20 构建；Chromium 路由与登录契约自测 | 通过：3 个单元测试；无 pageerror |
| S0-6 CI | GitHub Actions 的 Ruff/格式/typecheck/pytest/ESLint/Prettier/Vitest/build 命令在本地执行；报告归档 | 本地通过；远端结果以该分支 GitHub Actions 为准 |
| S0-7 参考与许可 | 系统设计 §11 官方参考核查、引入前登记与安装后元数据清单核对 | 通过：见依赖许可文档与逐包清单 |

出口标准与 SM-01：`docker compose -f deploy/docker-compose.dev.yml up -d --wait` 后，API 与依赖服务健康；直接 API 及经前端代理的 `/healthz` 返回 HTTP 200，数据库与 Redis 检查均 true；前端首页可打开，未登录重定向登录页。

## 测试证据

原始 XML、JSON 与截图保留于仓库根目录 `.artifacts/sprint-0/`，由 `.gitignore` 排除，不随 Git 推送。远端 CI 报告通过 GitHub Actions artifacts 保存。此处仅提交验收结论与复现方式；依赖逐包许可清单属于 S0-7 交付文档，保留版本控制。

- 后端完整套件：7/7 通过，整体行覆盖率 100%（175 条语句）。本地原始报告：`.artifacts/sprint-0/sprint-0-backend-junit.xml`、`.artifacts/sprint-0/sprint-0-backend-coverage.xml`。
- 前端：3/3 通过。本地原始报告：`.artifacts/sprint-0/sprint-0-frontend-junit.xml`。Node 20 容器的 lint、格式、类型、测试、生产构建均通过；构建入口 JS 约 398 kB（gzip 约 133 kB）。
- 浏览器：本地检查结果与截图：`.artifacts/sprint-0/sprint-0-browser.json`、`sprint-0-login.png`、`sprint-0-workbench.png`（同目录）。覆盖未登录跳转、模拟登录契约成功进入工作台、刷新持久化、首登改密守卫、无页面运行错误。
- 许可：[登记与结论](../dependency-licenses.md)、[Python 清单](licenses-python.tsv)、[npm 锁文件清单](licenses-npm.tsv)。npm 安装审计 0 项漏洞。
- 复现命令见 [快速开始](../../README.md#快速开始sprint-0)。集成测试使用项目专用真实 PostgreSQL/Redis；CI 骨架使用 Actions service containers。后续业务/WS 集成套件按测试文档扩展 testcontainers。

## 边界与后续

本期真实后端仅提供健康检查和 OpenAPI，用户表不含种子账号。浏览器登录响应由测试路由模拟，不代表真实鉴权已完成；密码哈希、种子管理员、JWT、改密与登录限流依计划在 M1 实现。其他里程碑冒烟项不适用于 Sprint 0。

Starlette 当前对 TestClient 使用 httpx 给出迁移到 httpx2 的弃用提示；本期保留设计指定的 httpx，测试通过。本报告记录提交前的本地验收结果，远端工作流结论以 GitHub Actions 为准；本期不打里程碑 tag。
