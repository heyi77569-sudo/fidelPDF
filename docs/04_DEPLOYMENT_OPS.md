# FidelPDF 生产部署与运维指南（Docker Compose · V1.0）

> **隶属总纲**：[00_MASTER_PLAN.md](./00_MASTER_PLAN.md) ｜ **架构依据**：[02_BACKEND_ARCHITECTURE.md](./02_BACKEND_ARCHITECTURE.md)
> **部署基线**：单台纯 CPU 云服务器 **Docker Compose 全栈部署**（零 GPU、零 Redis、自动 HTTPS、一键启停）。

---

## 一、服务器规格与镜像构建基线

| 档位 | 全局开关与拓扑 | 适用阶段 | 推荐算力配比 |
| :--- | :--- | :--- | :--- |
| **Stage A（单机优先 · 默认）** | `FIDELPDF_DEPLOY_MODE=standalone`<br>1 台 4C8G / 8C16G 合跑 `control` + `worker` + `vision-svc` | V1.0 上线 & 14 天验证 | `api`×2、`vision-svc`×1、Worker Async+CPU 池(2 核) |
| **Stage B（多机弹性扩展）** | `FIDELPDF_DEPLOY_MODE=cluster`<br>1 控制面 + N 台纯 Worker 机 + 独立 `vision-svc`(可 GPU) + R2 | 日翻译 300～3,000+ 文档 | 每加 1 台 8C16G 机增 4 核 CPU 池，1 台 GPU 喂饱多机 OCR |
| **Stage C（多活高可用）** | `FIDELPDF_DEPLOY_MODE=cluster`<br>控制面加 **PgBouncer** + 多 `api` 节点（`job_id` 粘性）+ 托管 PG | 规模化高并发 | 消除全链路单点，按队列深度弹性扩缩 |

### 镜像打包铁律（消除线上冷启动翻车）
1. **系统字体打入镜像**：Python 镜像 `Dockerfile` 必须预装 `fonts-noto-cjk`、`fonts-noto-core`、`fonts-liberation`、`libgl1`、`libglib2.0-0`，彻底杜绝跨语言导出“豆腐块” `□`。
2. **ONNX 视觉模型构建期预热**：在 `vision-svc` 镜像 `docker build` 阶段预下载 `RapidOCR`（`PP-OCRv6_det/rec`）与 `PP-DocLayoutV3` ONNX 权重，**严禁线上容器启动时现拉外网模型**；`api` 与轻量 `worker` 进程不载入 ONNX 权重。
3. **Next.js Standalone 产出**：`web/next.config.*` 启用 `output: "standalone"`，生产镜像仅需 Node 22 Alpine（体积 `< 180 MB`）。

---

## 二、双 Compose 生产拓扑（同机合跑 / 多机拆分共用一套编排）

> **单机启动**：`docker compose -f docker-compose.control.yml -f docker-compose.worker.yml up -d`
> **异地新增 Worker 机**：仅拷贝 `.env.worker` 与 `docker-compose.worker.yml` 执行 `docker compose -f docker-compose.worker.yml up -d`（通过 VPC 内网或 WireGuard 连中心 PG，对象存储用 R2/S3，**Worker 机零公网入站端口**）。

### 2.1 控制面：`docker-compose.control.yml`（Caddy / Web / API / PostgreSQL）
```yaml
x-logging: &default-logging
  driver: json-file
  options: { max-size: "50m", max-file: "3" }      # 防容器日志无限膨胀打爆磁盘

services:
  caddy:
    image: caddy:2-alpine
    ports: ["80:80", "443:443"]
    volumes: ["./deploy/Caddyfile:/etc/caddy/Caddyfile:ro", "caddy_data:/data"]
    depends_on: [web, api]
    logging: *default-logging
    restart: unless-stopped

  web:
    build: ./web
    env_file: [.env.prod]
    environment: { INTERNAL_API_BASE: "http://api:8000" }
    healthcheck: { test: ["CMD-SHELL", "wget -qO- http://127.0.0.1:3000/robots.txt >/dev/null"], interval: 5s, timeout: 3s, retries: 5 }
    stop_grace_period: 20s
    mem_limit: 512m
    logging: *default-logging
    restart: unless-stopped

  api:
    build: { context: ., dockerfile: deploy/Dockerfile.backend }
    command: ["uvicorn", "fidelpdf.platform.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--timeout-graceful-shutdown", "30"]
    env_file: [.env.prod]
    environment: { FIDELPDF_VISION_OCR: "0", FIDELPDF_VISION_LAYOUT: "0" } # 严禁加载 ONNX
    volumes: ["workspaces_data:/data/workspaces"]
    depends_on: { postgres: { condition: service_healthy } }
    # /api/v1/healthz 深度探活：PG 连通 + LISTEN 监听存活 + StorageBackend 可写；收 SIGTERM 立即返 503 供 Caddy 摘流
    healthcheck: { test: ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/healthz', timeout=2)\""], interval: 5s, timeout: 3s, retries: 5 }
    stop_grace_period: 35s
    mem_limit: 1g
    logging: *default-logging
    restart: unless-stopped

  postgres:
    image: postgres:16-alpine
    env_file: [.env.prod]
    # Stage B 多机扩展时绑定 VPC/WireGuard 内网 IP（如 10.10.0.1:5432:5432），严禁 0.0.0.0 暴露公网
    command: ["postgres", "-c", "max_connections=150", "-c", "shared_buffers=1GB", "-c", "work_mem=16MB"]
    volumes: ["pg_data:/var/lib/postgresql/data"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $$POSTGRES_USER -d $$POSTGRES_DB"]
      interval: 5s
      timeout: 3s
      retries: 10
    mem_limit: 1536m
    logging: *default-logging
    restart: unless-stopped

volumes: { caddy_data: {}, pg_data: {}, workspaces_data: {} }
```

### 2.2 独立算力层：`docker-compose.worker.yml`（含共享 `vision-svc` + 轻量 Async/CPU Worker）
```yaml
x-logging: &default-logging
  driver: json-file
  options: { max-size: "50m", max-file: "3" }

services:
  vision-svc:                                       # 整机仅载 1 份 ONNX 模型，后期可单独迁至 GPU 机
    build: { context: ., dockerfile: deploy/Dockerfile.vision }
    command: ["uvicorn", "fidelpdf.platform.vision_svc.app:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1", "--timeout-graceful-shutdown", "15"]
    env_file: [.env.prod]
    environment: { OMP_NUM_THREADS: "2", ORT_NUM_THREADS: "2" }
    healthcheck: { test: ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/healthz', timeout=2)\""], interval: 5s, timeout: 3s, retries: 10 }
    stop_grace_period: 20s
    mem_limit: 1536m
    logging: *default-logging
    restart: unless-stopped

  worker-fast:
    build: { context: ., dockerfile: deploy/Dockerfile.backend }
    command: ["python", "-m", "fidelpdf.platform.worker", "--queues", "fast_preview", "--caps", "cpu_fast", "--async-jobs", "12", "--cpu-procs", "2", "--max-tasks", "50"]
    env_file: [.env.prod]
    environment: { FIDELPDF_VISION_ENDPOINT: "http://vision-svc:8001" }
    volumes: ["workspaces_data:/data/workspaces"]   # cluster 模式下仅作本地 /tmp NVMe 暂存
    stop_grace_period: 65s                          # 配合 SIGTERM 优雅完结当前页
    mem_limit: 1g
    logging: *default-logging
    restart: unless-stopped

  worker-heavy:
    build: { context: ., dockerfile: deploy/Dockerfile.backend }
    command: ["python", "-m", "fidelpdf.platform.worker", "--queues", "full_job,export", "--caps", "cpu_fast,cpu_heavy", "--async-jobs", "16", "--cpu-procs", "2", "--max-tasks", "25"]
    env_file: [.env.prod]
    environment: { FIDELPDF_VISION_ENDPOINT: "http://vision-svc:8001" }
    volumes: ["workspaces_data:/data/workspaces"]
    stop_grace_period: 65s
    mem_limit: 1536m
    logging: *default-logging
    restart: unless-stopped

# 同时在 worker.yml 声明，保证远程机单独运行 docker compose -f docker-compose.worker.yml up -d 不报缺卷
volumes: { workspaces_data: {} }
```
*(注：当扩展至 **> 3 台 Worker 机** 时，在 `docker-compose.control.yml` 中加 1 个 `edoburu/pgbouncer` 容器承接 Worker 短事务查询，API 的单连接 `PG LISTEN` 仍直连 PG 5432。)*

### Caddy 反向代理关键配置（SSE 零缓冲 + 主动摘流零 502）
```caddyfile
fidelpdf.com {
    request_body { max_size 110MB }

    handle /api/v1/jobs/*/events {
        reverse_proxy api:8000 {
            flush_interval -1           # 关闭 SSE 缓冲，保证 < 0.5s 首包推送
            health_uri /api/v1/healthz
            health_interval 2s
            lb_try_duration 3s          # 滚动切流瞬间自动重试到健康新容器
        }
    }
    handle /api/v1/* {
        reverse_proxy api:8000 {
            health_uri /api/v1/healthz
            health_interval 2s
            lb_try_duration 3s
            lb_policy uri_hash          # 多 api 节点时同一 job_id 粘性命中热缓存
        }
    }
    handle {
        reverse_proxy web:3000 {
            health_uri /robots.txt
            health_interval 2s
            lb_try_duration 3s
        }
    }
}
```

---

## 三、生产环境变量清单（`.env.prod` 模板 · 严禁提交 Git）

```dotenv
# 0. 全局唯一部署模式开关（前期优先 standalone；多机扩展时仅改这一项为 cluster 并填齐 R2 与 vision 地址）
FIDELPDF_DEPLOY_MODE=standalone        # standalone（默认·单机本地卷）| cluster（多机强制 S3/R2 + 外部 vision-svc）

# 1. PostgreSQL（cluster 模式 Worker 指向 VPC/WireGuard 内网地址，超 3 机经 PgBouncer）
POSTGRES_USER=fidelpdf
POSTGRES_PASSWORD=CHANGE_ME_STRONG_SECRET
POSTGRES_DB=fidelpdf
DATABASE_URL=postgresql+asyncpg://fidelpdf:CHANGE_ME_STRONG_SECRET@postgres:5432/fidelpdf
DATABASE_LISTEN_URL=postgresql://fidelpdf:CHANGE_ME_STRONG_SECRET@postgres:5432/fidelpdf

# 1.5 集群扩展参数（仅 FIDELPDF_DEPLOY_MODE=cluster 时必填，standalone 自动忽略）
S3_ENDPOINT_URL=https://<account>.r2.cloudflarestorage.com
S3_BUCKET=fidelpdf-jobs
S3_ACCESS_KEY_ID=...
S3_SECRET_ACCESS_KEY=...
FIDELPDF_VISION_ENDPOINT=http://vision-svc:8001
WORKER_HOST_NAME=node-01               # 区分节点心跳监控名

# 2. LLM 网关与引擎调优
FIDELPDF_BASE_URL=https://api.example.com/v1
FIDELPDF_API_KEY=CHANGE_ME_LLM_KEY
FIDELPDF_MODEL=deepseek-v4.1-flash
FIDELPDF_LLM_TIMEOUT=90
FIDELPDF_MAX_CONCURRENCY=6
FIDELPDF_DISABLE_THINKING=1
FIDELPDF_WORKSPACE_ROOT=/data/workspaces
FIDELPDF_WORKSPACE_TTL_HOURS=24
FIDELPDF_TM_PATH=off

# 3. 认证与安全（无状态 Access JWT + PG Refresh Token）
APP_ORIGIN=https://fidelpdf.com
JWT_SECRET=CHANGE_ME_64_HEX
JWT_ACCESS_TTL_MINUTES=20
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
RESEND_API_KEY=...                     # 6 位邮箱验证码发送（Resend）
ADMIN_EMAILS=you@fidelpdf.com          # 首次登录自动赋权 role='admin'
FIDELPDF_OPS_SECRET=CHANGE_ME_32_HEX   # Next.js /api/ops/revalidate 鉴权（与前端代码一致）

# 4. MoR 支付（Creem / LemonSqueezy / Paddle 三选一）
PAYMENT_PROVIDER=creem
PAYMENT_API_KEY=...
PAYMENT_WEBHOOK_SECRET=...
```

---

## 四、发布、回滚、备份与日常运维 SOP

### 4.1 单机零停机（用户无感）滚动升级与回滚 SOP
> 基于单台 4C8G/8C16G 富余内存，不加服务器、不上 K8s，通过 `scripts/deploy_rolling.sh` 逐服务执行 **「先扩新 → 探活进池 → SIGTERM 摘流停旧」**，常规发版**绝不重启 `postgres`、`caddy` 与 `vision-svc`**。

1. **数据库兼容铁律（Expand-Contract 两步法）**：滚动窗口内新旧代码会并存 ~30 秒，本次发版迁移**只允许增量扩展**（`ADD COLUMN` 可空/默认值、建新表/索引），严禁同版 `DROP / RENAME` 旧代码在读列；清理旧列放下一版。
2. **滚动切流顺序（`scripts/deploy_rolling.sh` 标准步骤）**：
   ```bash
   # 1. 拉代码并在后台构建新镜像（完全不影响线上流量）
   git pull --ff-only
   docker compose -f docker-compose.control.yml -f docker-compose.worker.yml build web api worker-fast worker-heavy

   # 2. 先跑向后兼容数据库迁移
   docker compose -f docker-compose.control.yml run --rm api alembic upgrade head

   # 3. 逐个滚动升级 api -> web -> worker-fast -> worker-heavy（以 api 为例）：
   #    a) 记录旧容器 ID；b) --scale api=2 --no-recreate --no-deps 拉起新容器；
   #    c) 轮询新容器 /api/v1/healthz == 200（Caddy 自动纳流）；
   #    d) 向旧容器发 SIGTERM（/healthz 立刻返 503 摘流；活跃 SSE 发 retry:1000 1s 无感重连新容器补拉；在途上传 30s 内完成）；
   #    e) 等待旧容器退出并 docker rm，随后 --scale api=1 恢复稳态。
   ./scripts/deploy_rolling.sh api web worker-fast worker-heavy

   # 4. 仅变更 Caddyfile 时热重载（零断连）；仅升级 ONNX 模型时再单独滚切 vision-svc
   docker compose -f docker-compose.control.yml exec caddy caddy reload --config /etc/caddy/Caddyfile

   # 5. 紧急回滚（切回上个 Tag 重新滚切，严禁回滚已入账账本数据）
   git checkout <prev_tag> && ./scripts/deploy_rolling.sh api web worker-fast worker-heavy
   ```

### 4.2 数据库备份与 24h 物理粉碎
- **PostgreSQL 每日定时冷备（宿主机 Cron，每日 03:00 UTC）**：
  ```bash
  docker compose -f docker-compose.control.yml exec -T postgres \
    pg_dump -U fidelpdf -Fc fidelpdf > /backups/fidelpdf_$(date +%F).dump
  # 保留本地 7 天，并通过 rclone 加密同步至 Cloudflare R2 / S3（保留 30 天）
  ```
- **24h 物理粉碎核查**：由 `worker-fast` 内置定时任务每 30 分钟扫描 `jobs WHERE expires_at < now() AND purged_at IS NULL`，通过 `StorageBackend.delete_prefix(workspace_relpath)` 清理本地目录或 R2/S3 对象（叠加 R2 Bucket 1-day Lifecycle 兜底），再原子更新 `purged_at = now(), status = 'purged'`。

### 4.3 V1.0 必配 5 条核心告警（接飞书/Telegram/Email Webhook）
| 告警项 | 触发阈值 | 排查第一动作 |
| :--- | :--- | :--- |
| **API 5xx 或探活失败** | 连续 3 次 `/healthz` 非 200 或 5xx 率 `> 1%` | 查 `docker compose logs --tail=100 api` 与 PG 连接数 |
| **队列拥堵 / 死信任务** | `task_queue` 积压 `> 50` 或新增 `status='dead'` | 查 LLM 供应商是否 429/宕机、是否需要扩挂新 Worker 机，核实失败页退点是否生效 |
| **Worker 节点失联** | `worker_heartbeats.last_seen_at` 超 `90s` 未更新且非 `draining` | 检查对应 Worker 机网络/WireGuard/OOM 状态，确认其余节点自动接管租约 |
| **容器 OOM / 磁盘告警** | 任意容器发生 OOM Kill 或磁盘占用 `> 80%` | 检查 24h 粉碎守护与 Worker 本地 `/tmp` 清理是否正常、适当下调并发数 |
| **支付 Webhook 异常** | `/api/v1/webhooks/payment` 出现任何非 200 | 立刻在 `/admin` 查未入账订单并用原始载荷校验签名/重推，防止客户付钱未到账 |
