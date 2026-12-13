# M1-7～10 连续实施验收

日期：2026-12-12。本轮按 M1-7 → M1-8 → M1-9 → M1-10 顺序实现并逐项执行验收。代码保留工作区，未自动提交/推送，不打里程碑 tag。

| 任务 | 交付与验收列 | 结果 |
|---|---|---|
| M1-7 | 上传引用消费→引擎快照→归一化→真实 ASR→播放产物→段落/用量/终态；10 分钟音频 30 分钟内完成 | tiny / CPU int8，600 秒英文公开演讲循环素材完整处理 151.455 秒，60 段，done/100%，记录 600000ms 用量 |
| M1-8 | 列表/详情/段落 + 成员权限 + 302/Range；回放可拖动 | local / 真实 MinIO 两个字节区间均为 206；原件/播放独立到期，撤权/软删后拒绝新访问 |
| M1-9 | 登录/首登改密/工作台/上传进度/详情播放器；上传→出稿→点段跳转 | Chromium 153 操作真实开发服务，12 项通过；接口毫秒时间与第三段 currentTime 测得 22000ms 对 22000ms，误差 0ms；实际媒体 Range 206，刷新仅一次，无 pageerror |
| M1-10 | 登录/用户管理/转写创建审计；audit 表有记录 | 事务/回滚/元数据脱敏集成通过；运行镜像浏览器联调实际产生 auth.login×2、auth.change_password×2、auth.logout×1、transcript.create×1 |

## 回归与检查

- 后端：全量 **162 passed / 1 skipped**，194.25 秒；随后追加验证真实发布器和最终事务故障回滚，**2 passed**（其中 1 项为更新后的既有用例，1 项新增）。合计验证 163 个不同用例；跳过项为必须显式提供离线模型的 600 秒基准，它已另行真实执行并通过。
- 合并覆盖率 **98.20%**；CI 的 31 个关键模块均 ≥85%，最低 88%。本轮新增读取权限 / 创建 / 审计 / 发布各 100%，快照 98.75%，生产转写 worker 95.52%。CI 增加对应门槛。没有用 mock 结果替代真模型性能验收。
- 后端 ruff check / format、strict mypy（57 个源文件）、pip check 通过；迁移隔离库升到 head→alembic check→降到 base→再升通过，运行开发库为 0006，alembic check 无差异。
- 前端：Node 20 下 ESLint、Prettier、vue-tsc、Vitest **12 passed**、Vite 生产构建通过。主 JS 621.94kB（gzip 198.88kB）；构建有默认 500kB chunk 提示，构建成功。
- 开发 Compose 的 api / worker / PostgreSQL / Redis / MinIO 健康，前端运行。默认引擎显式初始化为离线 tiny（CPU），模型位于独立只读卷；未变更现有用户的密码或默认权限。
- 两名专用浏览器测试账号、其转写/job、3 个受管对象均已通过 BlobStore/注册表清理；测试审计保留为匿名化记录。Git 忽略模型、音频、截图、构建/依赖目录与原始日志；git diff --check 通过。

最初的浏览器精度断言误用了界面整秒显示，遇到小数毫秒时间会误报；脚本已改为读取接口 start_ms，最终完整复跑通过。该修正只涉及验收脚本。

## 实施记录与边界

详见 [M1-7](m1-7.md)、[M1-8](m1-8.md)、[M1-9](m1-9.md)、[M1-10](m1-10.md)。jobs 加密快照补充见 [说明](m1-7-design-change-proposal.md)；播放器 `redirect=false` 的必要兼容参数已同步详细与存储设计，默认仍为 302，鉴权/签名 TTL 不变。

原始证据均在忽略目录：`.artifacts/m1-final/{backend.log,extra.log,coverage.xml,junit.xml,coverage-gates.json,frontend-node20.log,browser.log,browser-audit-cleanup.json}`、`.artifacts/m1-7/{benchmark.json,benchmark.log}` 和 `.artifacts/m1-9-browser.json` / 截图。模型权重/音频不推远端；摘要报告与可复跑测试进入源码。

当前无 GPU，**A1-2 的 10 分钟中文 large-v3 / CUDA 完整性能验收未完成**；tiny/CPU/英文结果仅证明本轮任务验收列与完整业务链路。M3/M4 的编辑、导出、成员管理、引擎管理和周期清理按原计划实施。下一开发项为 **M2-1 实时会话模型与状态机 API**。
