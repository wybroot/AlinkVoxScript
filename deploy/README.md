# deploy

开发编排见 docker-compose.dev.yml；生产 TLS 与 GPU 部署于 M4 实现。

详见[根目录快速开始](../README.md#快速开始sprint-0)与[验收报告](../docs/reports/sprint-0.md)。


M1-11 加入独立 MinIO 数据卷与私有桶初始化服务；S3 端口 59000、控制台 59001，覆盖变量见 Compose。`minio-init` 仅初始化桶及私有策略，不运行数据库迁移。API 对同一 MinIO 数据卷只读挂载以探测真实磁盘容量。服务镜像固定内容摘要，不使用 latest。

MinIO Server 为独立 AGPL 服务、Python SDK 为 Apache-2.0、FFmpeg 为 Debian GPL 构建，分发说明见 [依赖许可证登记](../docs/dependency-licenses.md)。生产使用独立服务账号、实际浏览器可达 S3 endpoint 与对应 CORS Origin；TLS/生产加固由 M4 部署任务完成。
