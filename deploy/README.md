# deploy

开发编排见 [docker-compose.dev.yml](docker-compose.dev.yml)。生产使用 [vox](vox) 初始化、预检和备份，部署与恢复步骤见[运维手册](../docs/operations.md)。GPU 映射不包含 CUDA 运行库。

详见[根目录快速开始](../README.md#开发环境快速开始)与[交付核对](../docs/reports/release-readiness.md)。


M1-11 加入独立 MinIO 数据卷与私有桶初始化服务；S3 端口 59000、控制台 59001，覆盖变量见 Compose。`minio-init` 仅初始化桶及私有策略，不运行数据库迁移。API 对同一 MinIO 数据卷只读挂载以探测真实磁盘容量。服务镜像固定内容摘要，不使用 latest。

MinIO Server 为独立 AGPL 服务、Python SDK 为 Apache-2.0、FFmpeg 为 Debian GPL 构建，分发说明见 [依赖许可证登记](../docs/dependency-licenses.md)。生产通过同源 HTTPS 代理签名链接，PUBLIC_URL 必须与浏览器地址一致。
