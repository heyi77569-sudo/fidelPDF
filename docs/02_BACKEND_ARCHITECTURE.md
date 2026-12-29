# FidelPDF 后端产品架构、数据库与并发设计（V1.0）

> **隶属总纲**：[00_MASTER_PLAN.md](./00_MASTER_PLAN.md) ｜ **技术栈**：Next.js 15 + FastAPI + Python Multi-Process Worker + **PostgreSQL 16** + **Docker Compose**
> **核心目标**：将当前单进程原型 [app.py](file:///d:/personal-project/fidelPDF/src/fidelpdf/server/app.py) 升级为**不 OOM、不锁死 SSE、扣点绝不超卖、支付严格幂等、可独立压测扩容**的商业化后端架构。

---

## 一、全局唯一部署开关与总体架构（`standalone` 单机优先 · `cluster` 零重构切换）

### 1.1 全局唯一模式开关：`FIDELPDF_DEPLOY_MODE`
全仓**禁止散落多套独立部署开关**，统一由配置文件中**唯一的** `FIDELPDF_DEPLOY_MODE`（默认 `standalone`）在启动工厂中自动装配基础设施适配器，并对缺失依赖执行启动期 `fail-fast` 强校验（业务代码内严禁出现 `if mode == ...` 分支）：

| 能力维度 | `FIDELPDF_DEPLOY_MODE=standalone`（**前期优先 · 默认**） | `FIDELPDF_DEPLOY_MODE=cluster`（多 API / 多机 Worker） |
| :--- | :--- | :--- |
| **部署形态** | 单台 4C8G/8C16G Docker Compose 全包，开箱上线 | 多 `api` 节点 + N 台无状态 Worker 机 + 独立 `vision-svc`（可挂 GPU） |
| **文件存储 (`StorageBackend`)** | 自动装配 **`LocalStorage`**（共享 NVMe 卷，零 S3/R2 成本） | 自动装配 **`S3Storage`**（R2/S3/MinIO；缺失 `S3_BUCKET` 启动直接报错） |
| **上传/下载与活画布** | `api` 本地直传/直下；画布前端叠层预览 | 5 分钟 **Presigned URL** 直传/直下 + `api` 本地 NVMe LRU 缓存 + `job_id` 粘性路由 |
| **视觉推理 (`vision-svc`)** | 默认走同机单份 `vision-svc` 省 70% 内存（本地开发/单测未配端点时回退进程内直调） | 强制走外部 `vision-svc`（缺失 `FIDELPDF_VISION_ENDPOINT` 拒启，严禁 Worker 自载 ONNX） |
| **认证/队列/SSE/防脑裂** | **两模式 100% 共享同一套实现**：无状态 JWT、PG 游客限流、PG `SKIP LOCKED` + 4 层 Fencing、不可变 `runs/{token}/`、单连接 `PG LISTEN` 广播 | 完全一致（确保 `standalone -> cluster` 零行为分叉） |

### 1.2 生产总体架构图

```mermaid
flowchart TD
    U["用户浏览器 / SEO访客"] --> C["Caddy 反向代理（HTTPS/TLS · SSE零缓冲 · job_id粘性）"]
    C -->|"/" / "/zh" / "/de" / "/ja" / "/app"| W["Next.js 15 容器 (web:3000)<br/>SSG/ISR 40+ SEO页 & 活画布前端"]
    C -->|"/api/v1/*"| A["FastAPI 容器 (api:8000 · 2 独立进程)<br/>无状态JWT/账本/SSE广播/读缓存<br/>零ONNX · 热路径零PDFium渲染"]
    A <--> PG[("PostgreSQL 16<br/>业务表 + 原子账本 + SKIP LOCKED队列<br/>+ LISTEN/NOTIFY 事件总线")]
    A <--> STO[("StorageBackend<br/>standalone: 本地NVMe卷<br/>cluster: Cloudflare R2 / S3")]
    PG <-->|"fast_preview / full_job"| WK["Worker 调度容器（Async I/O + 固定 CPU ProcessPool）<br/>单进程可挂 20+ 并发等LLM · 子进程0锁跑PDFium<br/>翻完顺手预渲染水印/无水印预览PNG"]
    WK <--> STO
    WK -->|"/ocr /layout /inpaint"| VS["vision-svc 容器（共享唯一1份 ONNX 模型）<br/>RapidOCR + PP-DocLayoutV3 + 可选LaMa<br/>后期可单独换 GPU 机喂饱 N 台 CPU Worker"]
    WK -->|"async httpx (带全局 Semaphore)"| LLM["OpenAI-Compatible LLM 网关"]
    A <-->|"Checkout & Webhook"| PAY["MoR 支付网关 (Creem/Paddle/LS)"]
```

---

## 二、核心并发瓶颈诊断与四层隔离设计

### 2.1 现网原型为什么不能直接扛多用户并发？
1. **PDFium 进程内全局互斥**：[pdfium_guard.py](file:///d:/personal-project/fidelPDF/src/fidelpdf/pdfium_guard.py) 使用 `PDFIUM_LOCK = threading.RLock()`，同一 Python 进程内渲染全部串行。
2. **ONNX 与 CPU/内存风暴**：`RapidOCR` + `PP-DocLayoutV3` + 200 DPI 整页光栅单次峰值内存达 **400～700 MB**，若直接放在 `api` 容器内通过 `asyncio.to_thread` 执行，3～5 个并发扫描件就会抢光 CPU 导致 SSE 心跳超时或整机 OOM 杀掉 API。
3. **无快慢车道隔离**：一个 120 页扫描件会占满线程池，导致新进来的 SEO 访客连“前 3 页快启”都要排队几分钟，直接毁掉转化率。

### 2.2 V1.0 四层并发隔离与背压策略

| 隔离层 | 具体实现机制 | 参数基线（以 4 vCPU / 8 GB VPS 为例） |
| :--- | :--- | :--- |
| **1. 进程角色物理拆分 + 视觉模型单份共享** | ① `api`（2 独立 OS 进程）永不加载 ONNX，常驻 `< 350 MB`；<br>② 重视觉推理（`RapidOCR` + `PP-DocLayoutV3` + `LaMa`）抽离至独立 **`vision-svc`** 容器，整机只驻留 **1 份模型（~500 MB）**，省 70% 内存且可独立切 GPU；**内部推理队列支持 `priority=high\|normal`（`worker-fast` 高优插队，绝不被长扫描件堵死）**；<br>③ Worker 瘦身至 `< 120 MB`/子进程，翻完每页顺手预渲染水印/无水印预览 PNG，使 `api` 热路径基本不碰 `PDFIUM_LOCK`。 | `api`: 2 独立 uvicorn 进程<br>`vision-svc`: 1 份 ONNX 共享服务（带高优队列）<br>`worker-fast` + `worker-heavy`: 纯轻量 CPU 池 |
| **2. 快慢双车道 + Async/CPU 解耦（并发 ×10）** | ① 队列分 `fast_preview`（前 3 页快启）与 `full_job`（全文导出），防大扫描件堵死新访客；<br>② **Worker 内部两段解耦**：主调度协程可同时持有 **10～30 个在途任务**挂起等 LLM HTTP（占 90% 耗时、0 CPU）；仅 Pass 0/1/2/5/9 借用固定 `ProcessPoolExecutor`（单线程 PDFium，0 锁竞争），用完 0.5s 立刻归还给下个文档！ | 4C8G 矢量文档可扛 **20～50** 并发在途任务；<br>扫描件瓶颈仅取决于 `vision-svc` CPU/GPU 核数 |
| **3. 内存与线程天花板** | CPU 子进程池每完成 `25～50` 次重任务自动优雅回收防内存碎片；`vision-svc` 统一收敛 `ORT_NUM_THREADS`，杜绝多进程抢核抖动；活画布拖拽微调在前端静图上叠 DOM/SVG 层 `0ms` 无锁预览。 | `vision-svc`: `ORT_NUM_THREADS=2`, `mem_limit: 1.5g`<br>Worker 子进程池: `max_workers=2`（8C16G 扩至 4） |
| **4. 准入限流与背压** | ① 游客 `guest_id` / `client_ip_hash` 每 24h 最多 **3 次**免费前 3 页预览（**强制查 PG `jobs` 表计数，严禁放进程内存，确保多 `api` 一致**）；<br>② 单登录用户最多 **2 个**并发 `running` 重任务；<br>③ 队列积压 `> 50` 个任务时新提交返回 `HTTP 503 + Retry-After`；<br>④ 单个 Worker 内 LLM 并发由 `FIDELPDF_MAX_CONCURRENCY=6` 控制，配合指数退避应对上游 `429`。 | 单文件 ≤ `100 MB` / ≤ `300 页`；<br>画布单页渲染与改字重排仍在 `api` 快速路径（`< 150ms`，受单页 PNG 磁盘缓存保护） |

### 2.3 跨进程 SSE 多路复用推送（单连接 Fan-out Hub，不打爆 PG 连接数）
- **严禁 1 浏览器 = 1 条 PG 连接**：每个 `api` worker 进程只维护 **1 条** 直连 PG（走 `DATABASE_LISTEN_URL`，绕过 PgBouncer）的 `LISTEN fidel_job_events` 连接，进程内用 `dict[job_id, set[asyncio.Queue]]` 做内存广播（1,000 并发浏览器仅占 2 条 PG 连接；PG 全局广播确保任意台 `api` 均能收到异地 Worker 进度）。
- **轻量载荷规避 8 KB 上限**：Worker 事务内先写 `job_events(seq BIGSERIAL, job_id, event_type, payload)`，再发 `SELECT pg_notify('fidel_job_events', '{"job_id":"...","seq":12,"event":"page_done"}')`（严控 `< 200 字节`，绝不把整页大 IR 塞入 `NOTIFY`；前端按需拉 `GET /ir`）。
- **零丢消息、零乱序建立顺序（防时间窗竞态）**：`GET /api/v1/jobs/{job_id}/events` 建立连接时必须**① 先注册本地 `subs[job_id].add(q)` 开始缓冲实时通知 → ② 再查 `job_events WHERE job_id = $1 AND seq > $last_event_id` 补发历史遗漏 → ③ 消费 `q` 时跳过 `seq <= last_sent_seq` 去重**，每 15 秒发 `: ping` 保活，终态自动关流。
- **单连接闪断与静默半开自愈（V1.0 强制门禁）**：`PostgresEventBus` 监听协程必须同时启用：① **每 20s 执行一次 `SELECT 1` 探活（5s 超时主动断连）+ TCP Keepalive**（防 NAT/VPC 静默半开假死）；② 断连后指数退避自动重连（`0.5s → 1s → 2s → 5s` 上限）；③ **重连成功立即向所有活跃 `subs` 队列广播 `_CATCHUP` 哨兵**，驱动每条在线 SSE 立刻从 `job_events` 增量补拉 `seq > last_sent_seq`（未来每秒事件超万级时，零改动将 `EventBus` 换为 `RedisEventBus`）。

### 2.4 多 API 与多机 Worker 水平扩展设计（V1.0 预留零重构抽象）
为保证从 **Stage A（单机）→ Stage B（1 控制面 + N 台纯 Worker 机）→ Stage C（多 API 多活）** 平滑扩展且业务代码零重写，V1.0 必须固化以下 6 项约束：
1. **无状态 JWT 鉴权（热路径 0 查库）**：登录签发短期 **Access JWT（15～30 分钟，`HttpOnly + Secure + SameSite=Lax` Cookie，含 `{sub, role, ver}`）** + 长期 **Refresh Token（30 天，哈希存 PG `refresh_tokens`）**；99% 的业务/画布/SSE 请求直接本地验签，改权限或封号通过删 Refresh 记录并递增 `users.token_version` 吊销。
2. **文件存储抽象（`StorageBackend`）**：由 `FIDELPDF_DEPLOY_MODE` 自动切换（`standalone` → `LocalStorage`，`cluster` → `S3Storage` Cloudflare R2/S3/MinIO），无需单独维护多套开关；`cluster` 下大文件上传/下载自动走 **5 分钟 Presigned URL** 直出不占 API 带宽。
3. **远程 Worker 本地暂存 + 不可变代际目录**：异地 Worker 抢单后拉到本地 `/tmp/fidel_work/{job_id}` NVMe 跑全套引擎，产物只写入 `runs/{fence_token}/` 不可变路径（绝不覆写同一固定路径，防网络分区脑裂脏覆盖），完成后清空本地盘。
4. **多 API 活画布 `<150ms` 微调**：`api` 维护本地 NVMe LRU 读穿缓存（首改从 R2 拉 `clean_base.pdf` + `ir.json`）+ `jobs.ir_version` 乐观锁回写 R2；多 `api` 节点时 Caddy/LB 对 `/api/v1/jobs/{job_id}/*` 按 `job_id` 做一致性哈希粘性路由。
5. **调度粒度与跨页表格边界**：V1.0 严格按**文档（Job）派发给 1 个 Worker 进程**（跨机靠多文档并行，单文档内靠多线程并发调 LLM），完整保护 `_link_cross_page_tables`、`FlowLink` 跨页续段、`prescan_glossary` 与跨页全局字号（前 3 页→剩余页表头衔接由 [fast_start.py](file:///d:/personal-project/fidelPDF/src/fidelpdf/fast_start.py#L158-L174) 的 `_propagate_boundary_table_headers` 处理）；未来若需多机合力 20 秒加速 300 页扫描巨著，采用 **Map-Reduce 拆法**（只把无跨页依赖的 Pass 2 OCR/修图按页切片 Map 出去，Reduce 汇合单节点跑完 `finalize_cross_page_layout` 后再按 `FlowLink` 原子组并发翻译）。
6. **内网安全与连接池隔离**：远程 Worker 机器**零公网入站端口**，仅经 **VPC 内网或 WireGuard/Tailscale** 主动连中心 PG + HTTPS 连 R2/LLM；超 3 台机在 PG 前挂 **PgBouncer（Transaction 模式）**，`api` 单条 `LISTEN` 连接走 `DATABASE_LISTEN_URL` 直连绕过 PgBouncer。

---

## 三、PostgreSQL 16 数据库设计（ER 关系与生产 DDL）

> 统一使用 `TIMESTAMPTZ`（UTC 存储）、`JSONB` 扩展遥测；**主键分表策略**：对外暴露的业务主表（`users`/`jobs`/`payment_orders`/`glossaries`/`refresh_tokens`）统一用 **RFC 9562 `UUIDv7`**（应用层生成传入 + PG 16 兜底 `uuid_generate_v7()`，保证最右顺写不产生随机中间页劈裂），高频写入表（`credit_ledger`/`task_queue`/`job_events`/`audit_logs`）用 **`BIGINT` (`BIGSERIAL`)**。迁移采用 **Alembic**，连接池用 `asyncpg` + `SQLAlchemy 2.0 async`（`api` 池 `min=5, max=20`；每 `worker` 池 `min=1, max=4`）。

```mermaid
erDiagram
    users ||--o{ refresh_tokens : "rotates"
    users ||--o{ credit_ledger : "entries"
    users ||--o{ payment_orders : "pays"
    users ||--o{ jobs : "owns"
    users ||--o{ glossaries : "defines"
    jobs ||--o{ job_pages : "contains"
    jobs ||--o{ task_queue : "enqueues"
    jobs ||--o{ job_events : "emits"
    payment_orders ||--o| credit_ledger : "grants"
```

### 核心建表 DDL（13 张生产表）

```sql
-- 0. PG 16 兜底 RFC 9562 UUIDv7 生成函数（应用层优先生成传入，升级 PG 18+ 可直切内置 uuidv7()）
CREATE OR REPLACE FUNCTION uuid_generate_v7() RETURNS uuid AS $$
DECLARE
  v_time BIGINT := (extract(epoch FROM clock_timestamp()) * 1000)::BIGINT;
  v_bytes BYTEA := decode(lpad(to_hex(v_time), 12, '0'), 'hex') || substring(uuid_send(gen_random_uuid()) FROM 7 FOR 10);
BEGIN
  v_bytes := set_byte(v_bytes, 6, (get_byte(v_bytes, 6) & 15) | 112); -- version 7 (0111xxxx)
  v_bytes := set_byte(v_bytes, 8, (get_byte(v_bytes, 8) & 63) | 128); -- variant 10xxxxxx
  RETURN encode(v_bytes, 'hex')::uuid;
END;
$$ LANGUAGE plpgsql VOLATILE;

-- 1. 用户表（冗余余额非负约束 + JWT 强制吊销版本号）
CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
    email           CITEXT NOT NULL UNIQUE,
    oauth_provider  VARCHAR(24),                       -- 'google' | 'magic_link'
    oauth_sub       VARCHAR(128),
    role            VARCHAR(16) NOT NULL DEFAULT 'user' CHECK (role IN ('user','admin')),
    token_version   INTEGER NOT NULL DEFAULT 1,        -- 递增即可吊销旧 Refresh/敏感操作态
    credits_balance INTEGER NOT NULL DEFAULT 0 CHECK (credits_balance >= 0),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (oauth_provider, oauth_sub)
);

-- 2. JWT 刷新令牌表（常规请求走无状态 Access JWT 不查此表，仅 15~30m 续签查一次）
CREATE TABLE refresh_tokens (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash      CHAR(64) NOT NULL UNIQUE,
    expires_at      TIMESTAMPTZ NOT NULL,
    revoked_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_refresh_user ON refresh_tokens(user_id) WHERE revoked_at IS NULL;

-- 2.5 邮箱 6 位一次性验证码表（10 分钟有效，最多试错 5 次防爆破，用完即置 consumed_at）
CREATE TABLE email_otp_codes (
    id              BIGSERIAL PRIMARY KEY,
    email           CITEXT NOT NULL,
    code_hash       CHAR(64) NOT NULL,
    attempts        SMALLINT NOT NULL DEFAULT 0 CHECK (attempts <= 5),
    expires_at      TIMESTAMPTZ NOT NULL,
    consumed_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_otp_email_active ON email_otp_codes(email, created_at DESC) WHERE consumed_at IS NULL;

-- 3. MoR 支付订单表（防 Webhook 重复回调）
CREATE TABLE payment_orders (
    id                UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
    user_id           UUID NOT NULL REFERENCES users(id),
    provider          VARCHAR(24) NOT NULL,            -- 'creem' | 'lemonsqueezy' | 'paddle'
    provider_order_id VARCHAR(128) UNIQUE,
    sku               VARCHAR(32) NOT NULL,            -- 'pack_starter_15' | 'pack_pro_80' | 'pack_studio_350'
    amount_cents      INTEGER NOT NULL CHECK (amount_cents > 0),
    currency          CHAR(3) NOT NULL DEFAULT 'USD',
    credits_granted   INTEGER NOT NULL CHECK (credits_granted > 0),
    status            VARCHAR(20) NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending','paid','refunded','failed')),
    source_slug       VARCHAR(80),
    ref_job_id        UUID,
    webhook_payload   JSONB,
    paid_at           TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_orders_user_status ON payment_orders(user_id, status, created_at DESC);

-- 4. 不可变点数账本（所有加减点唯一真相来源，严格幂等）
CREATE TABLE credit_ledger (
    id              BIGSERIAL PRIMARY KEY,
    user_id         UUID NOT NULL REFERENCES users(id),
    delta           INTEGER NOT NULL CHECK (delta <> 0),
    balance_after   INTEGER NOT NULL CHECK (balance_after >= 0),
    tx_type         VARCHAR(32) NOT NULL CHECK (tx_type IN (
                      'purchase','unlock_deduct','retranslate_deduct',
                      'refund_failed_pages','refund_order','admin_adjust')),
    idempotency_key VARCHAR(128) NOT NULL UNIQUE,
    ref_order_id    UUID REFERENCES payment_orders(id),
    ref_job_id      UUID,
    reason          TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_ledger_user_time ON credit_ledger(user_id, created_at DESC);

-- 5. 文档翻译任务表
CREATE TABLE jobs (
    id                UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
    owner_user_id     UUID REFERENCES users(id),
    guest_id          UUID,                            -- 未登录游客 cookie ID，登录后认领
    client_ip_hash    CHAR(64),                        -- 游客 24h 防刷限流哈希（多 API 共享）
    source_slug       VARCHAR(80),                     -- SEO/社媒归因来源
    filename          VARCHAR(255) NOT NULL,
    file_sha256       CHAR(64) NOT NULL,
    file_size_bytes   BIGINT NOT NULL,
    src_lang          VARCHAR(16) NOT NULL DEFAULT 'auto',
    dst_lang          VARCHAR(16) NOT NULL,
    preset            VARCHAR(32) NOT NULL DEFAULT 'general',
    translate_images  BOOLEAN NOT NULL DEFAULT FALSE,
    page_count        INTEGER NOT NULL DEFAULT 0,
    estimated_credits INTEGER NOT NULL DEFAULT 0,
    charged_credits   INTEGER NOT NULL DEFAULT 0,
    status            VARCHAR(24) NOT NULL DEFAULT 'queued' CHECK (status IN (
                        'queued','parsing','preview_ready','unlocking',
                        'translating','ready','failed','purged')),
    unlocked_at       TIMESTAMPTZ,                     -- NULL=未解锁(仅带水印预览)，非NULL=可导出
    ir_version        INTEGER NOT NULL DEFAULT 1,      -- 活画布并发编辑乐观锁版本号（防多机覆盖）
    active_run_token  INTEGER NOT NULL DEFAULT 0,      -- 当前生效产物代际指针（指向 runs/{token}/）
    workspace_relpath VARCHAR(128) NOT NULL,           -- 本地路径或对象存储前缀，例：job_<uuid>
    expires_at        TIMESTAMPTZ NOT NULL DEFAULT (now() + INTERVAL '24 hours'),
    purged_at         TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_jobs_owner ON jobs(owner_user_id, created_at DESC) WHERE purged_at IS NULL;
CREATE INDEX idx_jobs_guest ON jobs(guest_id, created_at DESC) WHERE owner_user_id IS NULL;
CREATE INDEX idx_jobs_ip_24h ON jobs(client_ip_hash, created_at DESC) WHERE owner_user_id IS NULL;
CREATE INDEX idx_jobs_expire ON jobs(expires_at) WHERE purged_at IS NULL;
```

```sql
-- 6. 页级路由、解锁与计费明细表（精确核算每页 0 / 1 / 2 点、自选页码解锁与失败退点）
CREATE TABLE job_pages (
    job_id          UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    page_index      INTEGER NOT NULL,
    route_channel   VARCHAR(24) NOT NULL,              -- native_vector | ocr_inpainted | bypass_clean | bypass_visual
    credit_cost     SMALLINT NOT NULL CHECK (credit_cost IN (0, 1, 2)),
    unlocked        BOOLEAN NOT NULL DEFAULT FALSE,    -- 支持自选页码范围解锁与增量补解（仅扣未解锁页）
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','previewed','translated','failed')),
    qa_metrics      JSONB,                             -- min_font_scale, overflow_blocks, ghost_chars
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, page_index)
);

-- 7. PostgreSQL 原生异步任务队列（零 Redis，支持快慢车道与租约自愈）
CREATE TABLE task_queue (
    id                  BIGSERIAL PRIMARY KEY,
    queue_name          VARCHAR(24) NOT NULL CHECK (queue_name IN ('fast_preview','full_job','export')),
    required_capability VARCHAR(24) NOT NULL DEFAULT 'cpu_fast'
                        CHECK (required_capability IN ('cpu_fast','cpu_heavy','gpu_vision')),
    job_id              UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    task_type           VARCHAR(32) NOT NULL,          -- 'preview_3p' | 'translate_full' | 'retranslate_page' | 'export_pdf'
    priority            SMALLINT NOT NULL DEFAULT 10,  -- 越大越优先（fast_preview=100, full_job=10）
    status              VARCHAR(16) NOT NULL DEFAULT 'queued'
                        CHECK (status IN ('queued','running','succeeded','failed','dead')),
    attempts            SMALLINT NOT NULL DEFAULT 0,   -- 同时充当单调递增 Fence Token（代际号）
    max_attempts        SMALLINT NOT NULL DEFAULT 3,
    locked_by           VARCHAR(64),
    locked_until        TIMESTAMPTZ,                   -- 服务端 90s 租约（Worker 每 20s 续约，暴毙 90s 内接管）
    run_after           TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload             JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_error          TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- 源头防重入：同一文档同类任务全集群同一时刻至多 1 条活任务
CREATE UNIQUE INDEX uniq_active_task_per_job ON task_queue(job_id, task_type)
    WHERE status IN ('queued','running');
CREATE INDEX idx_queue_pop ON task_queue(queue_name, required_capability, priority DESC, id ASC)
    WHERE status = 'queued';
CREATE INDEX idx_queue_lease ON task_queue(locked_until) WHERE status = 'running';

-- 8. SSE 持久化事件表（配合 LISTEN/NOTIFY 保证断线补齐）
CREATE TABLE job_events (
    seq             BIGSERIAL PRIMARY KEY,
    job_id          UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    event_type      VARCHAR(32) NOT NULL,
    payload         JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_job_events_lookup ON job_events(job_id, seq);

-- 9. 术语表 & 审计日志（支撑用户复用术语与 /admin 合规审计）
CREATE TABLE glossaries (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name            VARCHAR(80) NOT NULL DEFAULT 'default',
    entries         JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE audit_logs (
    id              BIGSERIAL PRIMARY KEY,
    actor_user_id   UUID REFERENCES users(id),
    action          VARCHAR(64) NOT NULL,
    target_id       VARCHAR(128),
    meta            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_time ON audit_logs(created_at DESC);
CREATE INDEX idx_audit_action_target ON audit_logs(action, target_id);

-- 10. 多机 Worker 节点存活与算力心跳表（支撑 /admin 监控与离线告警）
CREATE TABLE worker_heartbeats (
    worker_id       VARCHAR(64) PRIMARY KEY,           -- 例：node-hk-02:heavy:pid14
    host_name       VARCHAR(64) NOT NULL,
    queues          TEXT[] NOT NULL,
    capabilities    TEXT[] NOT NULL,                   -- 例：ARRAY['cpu_fast','cpu_heavy']
    active_tasks    SMALLINT NOT NULL DEFAULT 0,
    rss_mb          INTEGER NOT NULL DEFAULT 0,
    status          VARCHAR(16) NOT NULL DEFAULT 'online' CHECK (status IN ('online','draining','offline')),
    last_seen_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 11. SEO 场景动态覆写与发布表（方案 B：服务端 contentStore.ts 合并代码基线 + PG published 记录）
CREATE TABLE seo_scenarios (
    slug            VARCHAR(80) PRIMARY KEY,           -- 例：translate-legal-document
    status          VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
    payload         JSONB NOT NULL,                    -- 与前端 ScenarioSpec 同构（含 4 语种文案/FAQ/样张路径）
    version         INTEGER NOT NULL DEFAULT 1,
    updated_by      UUID REFERENCES users(id),
    published_at    TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_seo_published ON seo_scenarios(status) WHERE status = 'published';
```

---

## 四、高并发核心事务规范（绝不超卖、不重入、不僵死）

### 4.1 扣点解锁防超卖（悲观行锁 + `idempotency_key` + 自选页码增量解锁）
同一用户即使多标签页同时并发狂点「解锁导出」，数据库事务保证**对同一页至多扣减 1 次**：
```sql
BEGIN;
-- 1) 幂等短路：按 (job_id, dst_lang, canonical_page_range) 防重复扣点
SELECT id FROM credit_ledger WHERE idempotency_key = $idem_key;
-- 2) 锁定用户行与目标未解锁页，仅统计尚未解锁页的点数合计（支持增量补解）
SELECT credits_balance FROM users WHERE id = $user_id FOR UPDATE;
SELECT COALESCE(SUM(credit_cost), 0) INTO $cost FROM job_pages
  WHERE job_id = $job_id AND page_index = ANY($selected_pages) AND unlocked = FALSE FOR UPDATE;
-- 余额 < $cost -> ROLLBACK 并返 HTTP 402
-- 3) 扣减余额 + 写不可变流水 + 标记目标页 unlocked=TRUE + 写入 full_job 队列（同事务原子提交）
UPDATE users SET credits_balance = credits_balance - $cost, updated_at = now() WHERE id = $user_id
  RETURNING credits_balance INTO $new_balance;
INSERT INTO credit_ledger(user_id, delta, balance_after, tx_type, idempotency_key, ref_job_id)
  VALUES ($user_id, -$cost, $new_balance, 'unlock_deduct', $idem_key, $job_id);
UPDATE job_pages SET unlocked = TRUE, updated_at = now()
  WHERE job_id = $job_id AND page_index = ANY($selected_pages) AND unlocked = FALSE;
UPDATE jobs SET unlocked_at = COALESCE(unlocked_at, now()),
  charged_credits = charged_credits + $cost, status = 'translating' WHERE id = $job_id;
INSERT INTO task_queue(queue_name, job_id, task_type, priority, payload)
  VALUES ('full_job', $job_id, 'translate_full', 10, $payload);
COMMIT;
```

### 4.2 MoR 支付 Webhook 严格幂等入账
1. 必须先验签（HMAC-SHA256 + 防重放时间戳）；
2. 事务内锁定订单：`SELECT * FROM payment_orders WHERE id = $order_id FOR UPDATE`；
3. 若 `status = 'paid'` 直接返 `200 OK`；否则置 `status = 'paid'`、递增 `users.credits_balance`、插入 `credit_ledger(idempotency_key = 'order:' || provider_order_id)`；若订单绑定了待解锁 `ref_job_id` 且余额已够，前端轮询到 `paid` 后自动续跑解锁。

### 4.3 多机 Worker 抢单、4 层防脑裂双跑与崩溃自愈
```sql
WITH next_task AS (
  SELECT id FROM task_queue
  WHERE queue_name = ANY($queues)
    AND required_capability = ANY($capabilities)
    AND status = 'queued' AND run_after <= now()
  ORDER BY priority DESC, id ASC
  FOR UPDATE SKIP LOCKED
  LIMIT 1
)
UPDATE task_queue t
SET status = 'running', attempts = attempts + 1,
    locked_by = $worker_id, locked_until = now() + INTERVAL '90 seconds', updated_at = now()
FROM next_task WHERE t.id = next_task.id
RETURNING t.*;   -- 返回的 t.attempts 即本次执行的唯一单调递增 fence_token
```
**4 层防脑裂双跑防线（解决网络短暂隔离导致两个 Worker 跑同一文档）**：
1. **源头防重入**：`uniq_active_task_per_job` 部分唯一索引保证同一文档同类任务全集群至多 1 条活记录。
2. **本地单调时钟自杀看门狗（砍掉 99% 僵尸双跑与 LLM 浪费）**：服务端租约 **90s**，Worker 每 **20s** 续约，并在本地用 `time.monotonic()` 设 **80s 死线**（少 10s 余量）；网络分区导致续约失败时，第 80s 本地直接 `cancel()` 翻译协程自停，远在新 Worker 第 90s 接手之前。
3. **写库栅栏校验（DB Fencing）**：即使宿主机休眠复活绕过看门狗，Worker 更新进度/终态必带 `WHERE id = $tid AND locked_by = $me AND attempts = $my_token AND status = 'running'`；影响行数为 `0` 立即抛 `LeaseLostError` 中止。
4. **对象存储不可变路径 + 指针原子切换**：Worker 只向 `runs/{fence_token}/` 写入产物，绝不覆盖公共路径；仅通过防线 3 校验后才在 PG 原子更新 `jobs.active_run_token = $my_token`。新接管 Worker 拉回完整 `base_ir.json` 并按 `job_pages` 跳过已译页实现**页级断点续传**；达 `max_attempts=3`（毒药 PDF）熔断置 `dead` 并自动事务退还失败页点数；收 `SIGTERM` 置 `draining` 完结当前页优雅交接。

---

## 五、相对现网 `app.py` 的商业化 API 增量清单

| 分组 | 新增 / 改造接口 | 核心职责 |
| :--- | :--- | :--- |
| **认证与认领** | `POST /api/v1/auth/otp/send` · `POST /api/v1/auth/otp/verify` · `GET /api/v1/auth/google/callback` · `POST /api/v1/auth/refresh` · `GET /api/v1/auth/me` · `POST /api/v1/auth/logout` | Google OAuth + 邮箱 6 位验证码；无状态 Access JWT Cookie + Refresh 静默续签；登录自动认领同 `guest_id` 任务 |
| **点数与支付** | `GET /api/v1/billing/summary` · `POST /api/v1/billing/checkout` · `POST /api/v1/webhooks/payment` | 查余额/流水、创建 **Creem** 收银台订单、Webhook 幂等入账 |
| **任务商业改造** | `POST /api/v1/jobs`（入 `fast_preview` + 24h 同 `sha256` 查重）· `POST /api/v1/jobs/{id}/unlock`（支持 `page_range`）· `GET /api/v1/jobs/{id}/pages/{p}/image`（未解锁页强制水印）· `POST /api/v1/jobs/{id}/export`（仅导出 `unlocked=TRUE` 页，无解锁页返 `402`） | 补齐水印防白嫖、自选页码原子扣点、失败页自动退点与 `DELETE` 物理粉碎 |
| **运维后台** | `GET /api/v1/admin/funnel` · `GET/POST /api/v1/admin/orders`（补单/退款）· `GET /api/v1/admin/users` · `POST /api/v1/admin/users/{id}/credits` · `POST /api/v1/admin/users/{id}/revoke` · `GET /api/v1/admin/workers` · `POST /api/v1/admin/jobs/{id}/requeue` · `GET/PUT /api/v1/admin/seo/{slug}` · `POST /api/v1/admin/seo/{slug}/publish` · `POST /api/v1/admin/seo/upload-asset` · `GET /api/v1/admin/audit-logs` | 仅 `role='admin'` 可调，敏感写操作全量写 `audit_logs`；发布 SEO 自动调 Next.js `/api/ops/revalidate` 刷新 ISR |

---

## 六、最小核心引擎隔离与全栈可扩展接口（Protocol 抽象）

### 6.1 最小核心引擎零污染边界（严格单向依赖：`platform` → `core`）
- **最小核心引擎层**（`src/fidelpdf/{cli,pipeline,fast_start,canvas_ops,errors}.py` + `passes/` + `layout/` + `fonts/` + `ir/` + `vision/` + 本地调试台 `server/app.py`）：
  - **严禁引入任何 SaaS 依赖**（不 import `sqlalchemy`、`asyncpg`、`pyjwt`、`boto3`、Creem SDK 等）；
  - 保持现有全部 CLI 命令（`fidelpdf inspect / translate / render / qa / serve`）、参数、错误类型（`FidelPDFError`）与 `407` 单测 / `28` Golden 门禁 **100% 原样独立运行**（`pip install -e ".[dev,vision]"` 零 Docker/PG 即可跑完翻译任务）；
  - 未来可直接作为零 AGPL 商业 SDK / 企业私有化核心包单独交付。
- **商业化平台层**（新增 `src/fidelpdf/platform/`，依赖收口于可选扩展 `pip install -e ".[saas]"`）：
  ```text
  src/fidelpdf/platform/
  ├── config.py        # 全局唯一开关 FIDELPDF_DEPLOY_MODE=standalone|cluster + fail-fast 校验
  ├── protocols.py     # 下表 10 个全栈 Protocol 抽象接口
  ├── container.py     # AppContainer 单点装配工厂
  ├── db/              # SQLAlchemy 2.0 async + Alembic 13 表迁移 + RFC 9562 UUIDv7
  ├── adapters/        # Local/S3 Storage、PG Queue/EventBus/RateLimiter、Creem、JWT、Resend、HttpVision
  ├── services/        # 账本原子扣点、自选页码解锁、游客认领、防白嫖水印渲染、24h 粉碎
  ├── api/             # 生产商业 FastAPI 入口（鉴权/账本/任务/Webhook/Admin/Healthz）
  ├── worker/          # 薄调度壳：PG 抢单 + Fencing → 拉文件 → 调用最小核心引擎 → 回传产物
  └── vision_svc/      # 独立 ONNX 推理微服务入口（复用核心 vision/ 模块 + 高优队列）
  ```
- **Worker 独立性**：核心翻译引擎本身无感知调用来源（CLI、本地 `serve`、或集群 `platform/worker` 均通过同一核心接口驱动翻译）；`platform/worker` 仅负责队列调度、存储同步与状态上报，不改写核心翻译语义。

### 6.2 全栈 10 个可扩展接口边界（Protocol 清单）
所有基础设施与外部依赖均封装为 Python `typing.Protocol`，由唯一装配工厂 `src/fidelpdf/platform/container.py` 在启动时根据 `FIDELPDF_DEPLOY_MODE` 注入：

| # | 抽象接口 (`Protocol`) | V1.0 优先实现（`standalone` 默认） | 后期零改动扩展目标（`cluster` / 增长期 / V1.5） |
| :-: | :--- | :--- | :--- |
| 1 | **`StorageBackend`**<br>`put / get / presign_get / presign_put / delete_prefix` | `LocalStorageBackend`（本地 NVMe 共享卷） | `S3StorageBackend`（Cloudflare R2 / S3 / MinIO / OSS） |
| 2 | **`VisionProvider`**<br>`ocr_page / detect_layout / inpaint_mask` | `HttpVisionProvider`（同机 `vision-svc`）<br>`LocalVisionProvider`（开发/单测直调） | 独立 GPU 推理集群（CUDA ONNX / Triton / 高精度云 OCR） |
| 3 | **`TaskQueueBackend`**<br>`enqueue / claim_next / heartbeat / ack / nack / reap_expired` | `PostgresQueueBackend`（`SKIP LOCKED` + 4 层 Fencing） | PgBouncer 集群 / Redis Streams / SQS |
| 4 | **`EventBus`**<br>`publish(job_id, ev) / subscribe(job_id, last_seq)` | `PostgresEventBus`（`job_events` + 单连接 `LISTEN` 广播） | Redis Pub/Sub / NATS / Kafka |
| 5 | **`PaymentGateway`**<br>`create_checkout / verify_webhook / parse_event / refund` | **`CreemGateway`**（V1.0 锁定主通道） | 多通道路由：Paddle / LemonSqueezy / Stripe / 支付宝 / 微信 |
| 6 | **`AuthProvider`**<br>`verify_access_jwt / issue_tokens / revoke / oauth_login` | `JwtAuthProvider`（Access JWT + PG `refresh_tokens`） | 微信扫码 / GitHub OAuth / 企业 SSO / **B 端商用 API Key** |
| 7 | **`RateLimiter`**<br>`check_and_consume(scope_key, limit, window_s)` | `PostgresRateLimiter`（查 PG 统计，多 API 一致） | `RedisRateLimiter`（高 QPS 内存滑动窗口） |
| 8 | **`TranslatorProvider`** *(现网已有)*<br>`translate_batch / shorten_text` | `OpenAICompatibleProvider` / `MockTranslatorProvider` | 多模型分级路由（标准 vs 专业 3× 模型、主备网关自动故障转移） |
| 9 | **`DocumentFormatAdapter`** *(V1.5 预留)*<br>`preflight / parse_to_ir / render_preview / write_back` | `PdfFormatAdapter`（封装现有 Pass 0～9） | `PptxAdapter` / `DocxAdapter` / `XlsxAdapter` / `EpubAdapter` |
| 10 | **`Notifier`**<br>`send_auth_email / send_ops_alert` | `ResendEmailNotifier` + `WebhookAlertNotifier` | AWS SES / Postmark / Slack / PagerDuty |

### 三条架构实现铁律（防止“假抽象”）
1. **单点装配、禁止散落分支**：只有 `container.py` 读取 `FIDELPDF_DEPLOY_MODE` 决定装配哪套实现；业务 Service 与 API 路由层**只依赖上述 `Protocol`**，严禁直接耦合 `boto3`、具体支付 SDK 或到处写 `if deploy_mode == "cluster"`。
2. **契约测试护航**：`StorageBackend`、`TaskQueueBackend`、`PaymentGateway` 等核心接口在 `tests/` 编写**参数化契约测试**，未来接入任意新实现（如新对象存储或新支付商）跑通同一套件即保证行为 100% 等价。
3. **只定接口、不堆死代码**：V1.0 只写清接口协议与当前所需实现（`standalone` 默认套 + `S3Storage`/`HttpVisionProvider` 轻量适配），未启用的远期实现不提前空写。
