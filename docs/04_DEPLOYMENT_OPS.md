# FidelPDF 生产部署与运维指南（Docker Compose · V1.0）

> **隶属总纲**：[00_MASTER_PLAN.md](./00_MASTER_PLAN.md) ｜ **架构依据**：[02_BACKEND_ARCHITECTURE.md](./02_BACKEND_ARCHITECTURE.md)
> **部署基线**：单台纯 CPU 云服务器 **Docker Compose 全栈部署**（零 GPU、零 Redis、自动 HTTPS、一键启停）。

---

## 一、服务器规格与镜像构建基线

| 档位 | 部署拓扑（纯 CPU，零 GPU） | 适用阶段 | 推荐算力配比 |
| :--- | :--- | :--- | :--- |
| **Stage A（单机冷启动）** | **1 台 4C8G / 8C16G**（合跑 `control` + `worker` + `STORAGE_BACKEND=local`） | V1.0 上线 & 14 天验证 | `api`×2、`worker-fast`×2、`worker-heavy`×2 |
| **Stage B（多机弹性扩展）** | **1 台控制面（4C8G） + N 台纯 Worker 机（8C16G/台）** + Cloudflare R2 | 日翻译 300～3,000+ 文档 | 每新增 1 台 8C16G 机增加 `worker-heavy`×4 |
| **Stage C（多活高可用）** | 控制面加 **PgBouncer** + 多 `api` 节点（`job_id` 哈希粘性）+ 托管 PG | 规模化高并发 | 消除全链路单点，按队列深度随时扩缩 Worker 机 |

### 镜像打包铁律（消除线上冷启动翻车）
1. **系统字体打入镜像**：Python 镜像 `Dockerfile` 必须预装 `fonts-noto-cjk`、`fonts-noto-core`、`fonts-liberation`、`libgl1`、`libglib2.0-0`，彻底杜绝跨语言导出“豆腐块” `□`。
2. **ONNX 视觉模型构建期预热**：在 `worker` 镜像 `docker build` 阶段预下载 `RapidOCR`（`PP-OCRv6_det/rec`）与 `PP-DocLayoutV3` ONNX 权重，**严禁线上容器启动时现拉外网模型**。
3. **Next.js Standalone 产出**：`web/next.config.*` 启用 `output: "standalone"`，生产镜像仅需 Node 22 Alpine（体积 `< 180 MB`）。

---

## 二、双 Compose 生产拓扑（同机合跑 / 多机拆分共用一套编排）

> **单机启动**：`docker compose -f docker-compose.control.yml -f docker-compose.worker.yml up -d`
> **异地新增 Worker 机**：仅拷贝 `.env.worker` 与 `docker-compose.worker.yml` 执行 `docker compose -f docker-compose.worker.yml up -d`（通过 VPC 内网或 WireGuard 连中心 PG，对象存储用 R2/S3，**Worker 机零公网入站端口**）。

### 2.1 控制面：`docker-compose.control.yml`（Caddy / Web / API / PostgreSQL）
```yaml
services:
  caddy:
    image: caddy:2-alpine
    ports: ["80:80", "443:443"]
    volumes: ["./deploy/Caddyfile:/etc/caddy/Caddyfile:ro", "caddy_data:/data"]
    depends_on: [web, api]
    restart: unless-stopped

  web:
    build: ./web
    env_file: [.env.prod]
    environment: { INTERNAL_API_BASE: "http://api:8000" }
    mem_limit: 512m
    restart: unless-stopped

  api:
    build: { context: ., dockerfile: deploy/Dockerfile.backend }
    command: ["uvicorn", "fidelpdf.server.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
    env_file: [.env.prod]
    environment: { FIDELPDF_VISION_OCR: "0", FIDELPDF_VISION_LAYOUT: "0" } # 严禁加载 ONNX
    volumes: ["workspaces_data:/data/workspaces"]
    depends_on: { postgres: { condition: service_healthy } }
    mem_limit: 1g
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
    restart: unless-stopped

volumes: { caddy_data: {}, pg_data: {}, workspaces_data: {} }
```

### 2.2 独立无状态 Worker：`docker-compose.worker.yml`（可同机启动，亦可部署到任意台算力机）
```yaml
services:
  worker-fast:
    build: { context: ., dockerfile: deploy/Dockerfile.backend }
    command: ["python", "-m", "fidelpdf.worker", "--queues", "fast_preview", "--caps", "cpu_fast", "--concurrency", "2", "--max-tasks", "50"]
    env_file: [.env.prod]
    environment: { OMP_NUM_THREADS: "2", ORT_NUM_THREADS: "2" }
    volumes: ["workspaces_data:/data/workspaces"]  # S3/R2 模式下仅作本地 /tmp NVMe 缓存
    stop_grace_period: 65s                         # 配合 SIGTERM 优雅完结当前页
    mem_limit: 2g
    restart: unless-stopped

  worker-heavy:
    build: { context: ., dockerfile: deploy/Dockerfile.backend }
    command: ["python", "-m", "fidelpdf.worker", "--queues", "full_job,export", "--caps", "cpu_fast,cpu_heavy", "--concurrency", "2", "--max-tasks", "25"]
    env_file: [.env.prod]
    environment: { OMP_NUM_THREADS: "2", ORT_NUM_THREADS: "2" }
    volumes: ["workspaces_data:/data/workspaces"]
    stop_grace_period: 65s
    mem_limit: 2560m
    restart: unless-stopped
```
*(注：当扩展至 **> 3 台 Worker 机** 时，在 `docker-compose.control.yml` 中加 1 个 `edoburu/pgbouncer` 容器承接 Worker 短事务查询，API 的单连接 `PG LISTEN` 仍直连 PG 5432。)*

### Caddy 反向代理关键配置（SSE 零缓冲 + 100 MB 上传上限）
```caddyfile
fidelpdf.com {
    request_body { max_size 110MB }

    handle /api/v1/jobs/*/events {
        reverse_proxy api:8000 {
            flush_interval -1           # 强制关闭 SSE 响应缓冲，保证 < 0.5s 首包推送
        }
    }
    handle /api/v1/* {
        reverse_proxy api:8000
    }
    handle {
        reverse_proxy web:3000
    }
}
```

---

## 三、生产环境变量清单（`.env.prod` 模板 · 严禁提交 Git）

```dotenv
# 1. PostgreSQL（多机 Worker 指向 VPC/WireGuard 内网地址，必要时经 PgBouncer）
POSTGRES_USER=fidelpdf
POSTGRES_PASSWORD=CHANGE_ME_STRONG_SECRET
POSTGRES_DB=fidelpdf
DATABASE_URL=postgresql+asyncpg://fidelpdf:CHANGE_ME_STRONG_SECRET@postgres:5432/fidelpdf
DATABASE_LISTEN_URL=postgresql://fidelpdf:CHANGE_ME_STRONG_SECRET@postgres:5432/fidelpdf

# 1.5 文件存储后端（单机 local / 多机切 s3 接 Cloudflare R2 或 MinIO）
STORAGE_BACKEND=local                  # local | s3
S3_ENDPOINT_URL=https://<account>.r2.cloudflarestorage.com
S3_BUCKET=fidelpdf-jobs
S3_ACCESS_KEY_ID=...
S3_SECRET_ACCESS_KEY=...
WORKER_HOST_NAME=node-01               # 区分多机心跳监控节点名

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
RESEND_API_KEY=...                     # Magic Link 邮件发送
OPS_REVALIDATE_SECRET=CHANGE_ME_32_HEX # Next.js /api/ops/revalidate 鉴权

# 4. MoR 支付（Creem / LemonSqueezy / Paddle 三选一）
PAYMENT_PROVIDER=creem
PAYMENT_API_KEY=...
PAYMENT_WEBHOOK_SECRET=...
```

---

## 四、发布、回滚、备份与日常运维 SOP

### 4.1 标准化上线与热回滚流程
```bash
# 1. 拉取代码并构建新镜像（不停现有服务；单机同时传双 Compose，远程机仅传 worker）
git pull --ff-only
docker compose -f docker-compose.control.yml -f docker-compose.worker.yml build

# 2. 先执行向后兼容的数据库迁移（Alembic 严格采用 Expand-Contract 策略）
docker compose -f docker-compose.control.yml run --rm api alembic upgrade head

# 3. 滚动拉起新容器并探活（Worker 收到 SIGTERM 自动优雅完结当前页再切换）
docker compose -f docker-compose.control.yml -f docker-compose.worker.yml up -d
curl -fsS https://fidelpdf.com/api/v1/healthz

# 4. 紧急回滚（回切旧 Git Commit 镜像并重建，严禁回滚已入账账本数据）
git checkout <prev_tag> && docker compose -f docker-compose.control.yml -f docker-compose.worker.yml up -d --build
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
