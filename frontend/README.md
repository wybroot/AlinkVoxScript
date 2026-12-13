# frontend

Vue 3 工作台。启动和检查命令见根目录 README。

详见[根目录快速开始](../README.md#开发环境快速开始)与[交付核对](../docs/reports/release-readiness.md)。

M1 工作台已接真实 API：管理员创建账号→登录→首登改密→上传文件→自动出稿→点段跳转。中文/英语可选；默认引擎必须由后端 seed CLI 初始化，离线模型准备见 backend/README.md。上传逐块计算 SHA-256，原生播放器用鉴权后签名地址支持 Range。

`e2e/m1.mjs` 是需要真实服务/离线模型的独立浏览器验收脚本，不在普通 Vitest 中下载模型或模拟出稿。运行配置和测试账号清理要求见 docs/reports/m1-9.md。

实时转写从 `/live/new` 开始，主持端 `/live/:id` 需要 localhost 或 HTTPS 下的麦克风权限和 AudioWorklet。观众链接 `/live/:id/view` 要求登录，不包含采集令牌。浏览器复验用 `e2e/live.mjs` 和 `e2e/viewer.mjs`，准备步骤见 [M2-7～10 报告](../docs/reports/m2-10.md)。

已完成的稿件可在详情页导出 Markdown、TXT、Word、PDF，查看和恢复历史版本。`e2e/exports.mjs` 使用专用测试稿件验证下载、恢复与锁定，见 [M3-7～8 报告](../docs/reports/m3-8.md)。
