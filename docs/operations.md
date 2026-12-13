# 声笺部署与运维

以下命令在仓库根目录执行。Linux 主机准备 Docker Compose v2、OpenSSL、Bash、tar 和 sha256sum。将 VOX_STATE 放在持久化数据盘（建议 2 TB），VOX_MODELS 指向离线模型根目录，确保容器 UID 10001 能读模型。所有操作使用同一组环境变量；默认项目 vox-prod，默认仅监听 127.0.0.1:8443。多个实例分别指定 COMPOSE_PROJECT_NAME、VOX_TAG、端口和数据路径。

```bash
export VOX_STATE=/srv/vox/state VOX_MODELS=/srv/vox/models
export VOX_HOST=voice.example.internal VOX_PORT=443 VOX_BIND=0.0.0.0
export VOX_MODEL=large-v3
deploy/vox up
deploy/vox ps
curl --cacert "$VOX_STATE/tls/server.crt" https://voice.example.internal/healthz
```

- 模型准备见 [后端说明](../backend/README.md)。首次初始化使用 VOX_MODEL，后续从后台切换。分离模型需要 WITH_PYANNOTE=1 后重新构建。
- 首次生成 config.env、tls/server.crt、tls/server.key 和 admin.password。登录 admin 后立即改密。重复执行仅补缺失项，不重置账号。配置文件中 PUBLIC_URL 必须和浏览器访问的协议、域名及端口一致。生产用内部 CA 证书链替换自签证书，客户端信任 CA 后重启 web。不要将密钥目录提交或公开。
- 入口只暴露 HTTPS。Nginx 提供静态文件、API、WebSocket 和 /voxnote/ 私有桶签名请求。API 保持单进程，worker 并发 1，Beat 单实例。Redis 用于队列和实时状态，不作为稿件事实源。首次上线跑登录改密、上传、回放、实时开始/停止、中文 PDF 和摘要冒烟。
- 更换版本前安排维护窗口，停止入口流量，等待任务和录音结束，备份并记录当前 Git 版本、镜像标签、外部模型目录。升级时设置新的 VOX_TAG，再运行 deploy/vox up。回滚时用旧代码及镜像；不兼容迁移先恢复备份。

## 备份与恢复

使用有权完整读取数据卷的运维账号。备份目录必须是不存在的新绝对路径。先在上游停止新请求；脚本检查活跃工作，暂停写入，使用 pg_dump 和停机 MinIO 数据目录快照，结束后自动启动。备份包含数据库、对象、TLS 私钥和 Fernet 密钥，需加密异地保存；模型另备。每日演练校验，每次发布前验证独立恢复。

```bash
deploy/vox backup /backup/vox-01
deploy/vox ps
```

恢复到同版本的全新实例，在新主机或独立项目中操作，禁止覆盖运行中的数据目录。先在备份目录执行 `sha256sum -c SHA256SUMS`。以下命令回到仓库根目录执行，使用已构建的同版本镜像，保留原配置中的密钥。并存演练须更换端口与 PUBLIC_URL，另配匹配域名的证书。

```bash
export COMPOSE_PROJECT_NAME=vox-recovery VOX_STATE=/srv/vox/recovery
mkdir -p "$VOX_STATE/scratch"
tar -C "$VOX_STATE" -xf /backup/vox-01/files.tar
deploy/vox up -d --wait postgres redis minio
deploy/vox exec -T postgres pg_restore -U vox -d vox --exit-on-error < /backup/vox-01/vox.dump
deploy/vox run --rm -T --no-deps --user 0 api chown 10001:10001 /data
deploy/vox up -d --no-build --wait
```

检查 /healthz、登录、历史稿件、回放、导出与引擎解密，再恢复入口。新库为空时若 pg_restore 出错，保持入口关闭并从空库重新恢复。

### 重启和恢复后复验

仅在可信隔离环境执行 `frontend/e2e/deploy.mjs`（Chromium 忽略证书错误；另用上文 curl 校验证书）。默认模式会上传文件。复验已有稿件时必须指定 VERIFY_TRANSCRIPT，使用已完成、含播放音频且演练期间不编辑的稿件，脚本登录后只读稿件，不建新任务。挂载测试管理员当前密码到 /qa/test.password；Playwright 与 Chromium 路径按实际环境设置。

```bash
export BASE_URL=https://localhost:19443 VERIFY_TRANSCRIPT='替换为稿件UUID'
node frontend/e2e/deploy.mjs
# 首次记录输出中的 sha256；重启后使用原地址，独立恢复后改为新地址
export BASE_URL=https://localhost:19444 EXPECT_SHA256='替换为首次输出的sha256'
node frontend/e2e/deploy.mjs
```

检查的是页面已渲染段落与完整播放音频的联合摘要。另用数据库核对会话、任务、原件和版本记录。不得公开备份、密码或签名链接。

## 排障

生产默认通过内网 asr_service 使用单模型 CPU 推理，空闲 15 分钟卸载。可在 config.env 设置 MODEL_IDLE_UNLOAD_MINUTES 后重新部署。ASR_SERVICE_TOKEN 由脚本生成，勿公开，Nginx 不代理内部接口。GPU 环境需提供 NVIDIA Container Toolkit 与匹配 CTranslate2 的 CUDA/cuDNN 运行库，设置 VOX_GPU=1 仅为推理容器保留 GPU 0。未安装运行库的 CPU 镜像不能仅靠设备映射启用 CUDA。

服务不可用时返回 ENGINE_UNAVAILABLE。先用 `deploy/vox ps` 核对 asr_service，再检查模型目录和令牌。开发或应急切换时在 config.env 设 `ASR_SERVICE_URL=`，重建 API 与 worker（`deploy/vox up -d --no-build api worker`），两者改为进程内 CPU 解码。恢复远程时删除该行并重新创建容器。不要在录音进行中切换。

- `deploy/vox logs --tail 100 api worker beat` 查看错误码。503 时先看 /healthz 的数据库与 Redis 检查，再查默认引擎、模型权限、MinIO 和磁盘。80% 告警，90% 暂停上传。先用 `deploy/vox exec api python -m app.services.storage.cli cleanup --dry-run`，不要绕过注册表删对象。
- 上传或回放 403：核对 PUBLIC_URL、系统时间和反代 Host、签名是否过期。实时连不上：检查证书信任、Upgrade、采集令牌、会话占用和单进程配置。
- 任务长期排队：检查 worker 健康、Redis 和队列订阅；PDF 中文缺字核对 fonts-noto-cjk。密钥丢失从同批备份恢复，重新生成 Fernet 密钥无法解密旧引擎。
