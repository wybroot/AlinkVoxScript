# AlinkVoxScript（声笺）· 开发约定

本文件面向在本仓库工作的编码 agent。设计已定稿，实现前必须按顺序阅读下列文档。

## 必读文档

1. `docs/AlinkVoxScript-系统设计-v1.0.md` — 需求、架构、决策依据
2. `docs/AlinkVoxScript-详细设计-v1.0.md` — **实现前必读 §17「复审补充约定」**：管线部署位置、并发上限、竞态、时钟、WS 鉴权与背压等硬约定
3. `docs/AlinkVoxScript-开发计划-v1.0.md` — 任务拆分、顺序、估时（按任务 ID 执行）
4. `docs/AlinkVoxScript-测试要求-v1.0.md` — 用例编号与覆盖率门槛
5. `docs/AlinkVoxScript-冒烟与验收要求-v1.0.md` — 交付验收标准

## 铁律

- **只按设计文档实现**。文档矛盾或缺漏时，停止并提交「设计变更建议」，不自行发挥。
- **提交署名只使用仓库所有者本人**，不添加 `Co-Authored-By` 或任何共同作者行。
- v1 明确不做：公开可见性、对外 REST API、自助注册、SRT/VTT 导出、视频硬字幕、原生客户端、字级时间戳。
- 不复制 AGPL 系项目（Scriberr/Whishper 等）的代码，只借鉴思路；引入新依赖前登记许可证核查。
- 接口字段、表结构、实时参数变更必须同 PR 更新 `docs/` 对应章节。
- 新增功能必须附单元或集成用例；关键模块（权限、实时管线、版本锁、留存）覆盖率 ≥ 85%，整体 ≥ 70%。

## 当前状态

- 设计 v1.0 已收口，开发尚未开始。
- 下一步：Sprint 0（脚手架：目录结构、docker-compose.dev、FastAPI 骨架、Alembic 首迁移、Vue 骨架、CI 骨架）；交付后请更新本文档「快速开始」一节。
- 任务顺序与依赖见开发计划 §3，PR 描述中引用对应任务 ID（如 M2-12）。

## 分工

- 设计/审计角色：维护设计文档、评审接口与代码、核对测试与验收证据。
- 编码 agent：按任务 ID 实现，附测试证据；里程碑验收前配合冒烟清单。

## 编码规范摘要

- 后端：`ruff format` + `ruff check` + `mypy`；async SQLAlchemy 2.0；统一 `AppError(code)`，未知异常返回 `INTERNAL_ERROR` 并记录 trace id；禁止裸 SQL 拼接。
- 前端：ESLint + Prettier；Vue3 `<script setup lang="ts">`；状态集中在 Pinia；WS 生命周期统一封装（`useLiveSocket`）；摘要 Markdown 渲染必须 DOMPurify 清洗。
- 提交：`<type>(<scope>): 摘要`（feat/fix/test/docs/refactor/chore）；里程碑打 tag `v0.1.0`(M1) / `v0.2.0`(M2) / `v0.3.0`(M3) / `v0.4.0`(M4)。
- 时间一律 UTC 存储；音频时间戳由服务端样本计数换算（见详细设计 §17.5）。

## 快速开始

Sprint 0 完成后在此补充：本地启动、数据库迁移、测试、构建命令。
