# backend

FastAPI 后端。启动、迁移与检查命令见根目录 README。业务功能按 M1–M4 实现。

详见[根目录快速开始](../README.md#快速开始sprint-0)与[验收报告](../docs/reports/sprint-0.md)。

## M1-11 存储底座

实现与验收范围见 [M1-11 自测报告](../docs/reports/m1-11.md)。业务写入使用 `StorageService`，调用方管理数据库事务；不得绕过注册表直写原件、播放或导出路径。`build_playback` 下载受管原件、转码，再登记并上传播放对象。识别 WAV 通过 `normalized` 上下文管理，成功即删，异常保留 24h；`cleanup_scratch` 仅清理带失败标记的过期目录。

```bash
# 开发库迁移至 0002，建立文件、引用及外键所需基础表
docker compose -f deploy/docker-compose.dev.yml exec api alembic upgrade head
# 按类型 / 用户统计、磁盘水位（无后台页面时的管理入口）
docker compose -f deploy/docker-compose.dev.yml exec api python -m app.services.storage.cli stats
# 手动执行到期引用 / staging / 失败 WAV 清理；M4-9 接定时调度
docker compose -f deploy/docker-compose.dev.yml exec api python -m app.services.storage.cli cleanup
```

以上命令从仓库根目录运行。清理会实际删除已无引用的对象，重复执行不重复释放引用。数据库升级不自动改变既有引用期限，留存参数作用于新引用。

Compose 内 `S3_ENDPOINT=http://minio:9000`；浏览器用 `S3_PUBLIC_ENDPOINT=http://localhost:59000`，签名后不可改 host。本机开发两者均设 `http://localhost:59000`；跨机器访问使用浏览器真正可达的地址。CORS 开发 Origin 为 `http://localhost:5173`。`STORAGE_CAPACITY_DIR` 必须探测 MinIO 所在数据盘（Compose 已只读挂载），不能指向 API 容器系统盘。

`STORAGE_BACKEND=local` 使用 STORAGE_DIR 同构目录与签名 URL，默认驱动为 s3。本机开发还需将 ffmpeg/ffprobe 安装到 PATH。后端测试会同时验证 local/S3，需启动 MinIO；每条 S3 用例创建独立测试桶并清理，不操作开发桶。上传业务 API 在 M1-4 接鉴权后开放，目前没有临时身份入口。


## M1-1 初始管理员

先执行数据库迁移，再从仓库根目录运行以下命令（保留交互终端，默认不回显密码）：

```bash
docker compose -f deploy/docker-compose.dev.yml exec api python -m app.cli seed-admin --username admin --display-name 管理员
```

非交互部署使用 `--password-stdin`，通过受控管道向以下命令提供一行密码，不把密码写入命令参数、仓库或配置文件：

```bash
docker compose -f deploy/docker-compose.dev.yml exec -T api python -m app.cli seed-admin --username admin --display-name 管理员 --password-stdin
```

本机开发在 backend 目录执行 `python -m app.cli seed-admin ...`，使用 .env 中的数据库配置。新密码至少 8 个字符，UTF-8 编码不超过 72 字节；前后空格按密码原样保留，不接受 NUL。

成功输出 JSON（user_id、username、created），不输出密码或哈希。首次创建管理员会设置首登改密标志。重复运行保持原账号和密码，created=false；同名普通用户/禁用管理员报冲突，不会自动提升权限或恢复账号。失败退出码 1，输入取消退出码 130。

此命令完成用户与凭据初始化；JWT 登录、刷新、限流和首登改密 API 在 M1-2 接通，M1-1 不提供临时登录入口。验收见 [M1-1 自测报告](../docs/reports/m1-1.md)。
