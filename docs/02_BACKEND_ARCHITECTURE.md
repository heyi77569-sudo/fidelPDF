# FidelPDF 后端产品架构、数据库与并发设计（V1.0）

> **隶属总纲**：[00_MASTER_PLAN.md](./00_MASTER_PLAN.md) ｜ **技术栈**：Next.js 15 + FastAPI + Python Multi-Process Worker + **PostgreSQL 16** + **Docker Compose**
> **核心目标**：将当前单进程原型 [app.py](file:///d:/personal-project/fidelPDF/src/fidelpdf/server/app.py) 升级为**不 OOM、不锁死 SSE、扣点绝不超卖、支付严格幂等、可独立压测扩容**的商业化后端架构。

---

## 一、生产系统总体架构（Docker Compose 单机起步 · 横向可扩展）

```mermaid
flowchart TD
    U["用户浏览器 / SEO访客"] --> C["Caddy 反向代理（HTTPS/TLS · SSE零缓冲 · 限流）"]
    C -->|"/" / "/zh" / "/de" / "/ja" / "/app"| W["Next.js 15 容器 (web:3000)<br/>SSG/ISR 40+ SEO页 & 活画布前端"]
    C -->|"/api/v1/*"| A["FastAPI 容器 (api:8000 · 2 workers)<br/>仅处理鉴权/账本/上传/画布微调/SSE<br/>严禁加载 ONNX 重模型"]
    A <--> PG[("PostgreSQL 16<br/>业务表 + 原子账本 + SKIP LOCKED队列<br/>+ LISTEN/NOTIFY 事件总线")]
    A <--> VOL[("Shared NVMe Volume<br/>/data/workspaces/job_*<br/>24h TTL 物理粉碎")]
    PG <-->|"fast_preview 优先队列"| WF["Worker-Fast 进程池 (2 进程)<br/>专跑 Pass0-1 分诊 + 前3页水印快启"]
    PG <-->|"full_job 队列"| WH["Worker-Heavy 进程池 (2~4 进程)<br/>专跑全文 OCR/LaMa/翻译/矢量导出"]
    WF <--> VOL
    WH <--> VOL
    WH -->|"外部 API (带全局 Semaphore)"| LLM["OpenAI-Compatible LLM 网关"]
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
| **1. 进程角色物理拆分** | `api` 容器设置 `FIDELPDF_VISION_OCR=0` / `FIDELPDF_VISION_LAYOUT=0`，**永不加载 ONNX 模型**（常驻内存 `< 300 MB`）；所有解析/OCR/翻译/整本导出全部入 PG 队列，由独立 `worker` 容器执行。 | `api`: 2 uvicorn workers<br>`worker-fast`: 2 独立进程<br>`worker-heavy`: 2 独立进程（8C16G 可扩至 4 进程） |
| **2. 快慢双车道队列** | 任务队列分 `fast_preview`（Pass0-1 分诊 + 前 3 页带水印快启，最高优先级）与 `full_job`（付费解锁后的剩余页翻译与整本导出），确保 100 页大文件绝不阻塞新用户首屏体验。 | `worker-fast` 仅消费 `fast_preview`；<br>`worker-heavy` 优先消费 `full_job`，空闲时可兜底 `fast_preview` |
| **3. 内存与线程天花板** | 每个 Worker 子进程独立持有一个 `PDFIUM_LOCK` 互不阻塞；强制限制 ONNX/OpenCV 线程数防止线程爆炸；每完成 `25` 个重任务自动优雅重启子进程回收内存碎片（`max_tasks_per_child=25`）。 | `OMP_NUM_THREADS=2`<br>`ORT_NUM_THREADS=2`<br>容器硬限 `mem_limit: 2.5g` / worker 服务 |
| **4. 准入限流与背压** | ① 游客 IP / `guest_id` 每 24h 最多 **3 次**免费前 3 页预览；<br>② 单登录用户最多 **2 个**并发 `running` 重任务；<br>③ 队列积压 `> 50` 个任务时新提交返回 `HTTP 503 + Retry-After`；<br>④ 单个 Worker 内 LLM 并发由 `FIDELPDF_MAX_CONCURRENCY=6` 控制，配合指数退避应对上游 `429`。 | 单文件 ≤ `100 MB` / ≤ `300 页`；<br>画布单页渲染与改字重排仍在 `api` 快速路径（`< 150ms`，受单页 PNG 磁盘缓存保护） |

### 2.3 跨进程 SSE 零延迟推送（PostgreSQL `LISTEN/NOTIFY` + 断点续传）
- Worker 每完成 1 个阶段或 1 页翻译，先在事务内更新 `job_pages` / `jobs` 状态并写入 `job_events(seq BIGSERIAL, job_id, event_type, payload)`，随后执行 `SELECT pg_notify('job_ch_' || job_id, event_json)`；
- `api` 容器的 `GET /api/v1/jobs/{job_id}/events` 接口建立 SSE 连接时：
  1. 先查 `job_events WHERE job_id = $1 AND seq > $last_event_id` 补发历史遗漏事件（解决网络抖动断线丢页）；
  2. 再监听 PG `LISTEN` 通道实时转发新事件，每 15 秒发送 `: ping` 注释保活；
  3. 任务到达 `ready / preview_ready / failed` 终态后自动关闭流，释放连接。

---

## 三、PostgreSQL 16 数据库设计（ER 关系与生产 DDL）

> 统一使用 `TIMESTAMPTZ`（UTC 存储）、`UUID` 业务主键、`JSONB` 扩展遥测，迁移工具采用 **Alembic**，连接池使用 `asyncpg` + `SQLAlchemy 2.0 async`（`api` 池 `min=5, max=20`；每 `worker` 池 `min=1, max=4`）。

```mermaid
erDiagram
    users ||--o{ user_sessions : "owns"
    users ||--o{ credit_ledger : "entries"
    users ||--o{ payment_orders : "pays"
    users ||--o{ jobs : "owns"
    users ||--o{ glossaries : "defines"
    jobs ||--o{ job_pages : "contains"
    jobs ||--o{ task_queue : "enqueues"
    jobs ||--o{ job_events : "emits"
    payment_orders ||--o| credit_ledger : "grants"
```

### 核心建表 DDL（8 张主表 + 1 张事件表）

```sql
-- 1. 用户表（冗余余额 + 数据库级非负兜底约束）
CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email           CITEXT NOT NULL UNIQUE,
    oauth_provider  VARCHAR(24),                       -- 'google' | 'magic_link'
    oauth_sub       VARCHAR(128),
    role            VARCHAR(16) NOT NULL DEFAULT 'user' CHECK (role IN ('user','admin')),
    credits_balance INTEGER NOT NULL DEFAULT 0 CHECK (credits_balance >= 0),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (oauth_provider, oauth_sub)
);

-- 2. 会话表（只存 token SHA-256 哈希）
CREATE TABLE user_sessions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash      CHAR(64) NOT NULL UNIQUE,
    expires_at      TIMESTAMPTZ NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_sessions_user ON user_sessions(user_id);

-- 3. MoR 支付订单表（防 Webhook 重复回调）
CREATE TABLE payment_orders (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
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
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id     UUID REFERENCES users(id),
    guest_id          UUID,                            -- 未登录游客 cookie ID，登录后认领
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
    workspace_relpath VARCHAR(128) NOT NULL,           -- 例：job_<uuid>
    expires_at        TIMESTAMPTZ NOT NULL DEFAULT (now() + INTERVAL '24 hours'),
    purged_at         TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_jobs_owner ON jobs(owner_user_id, created_at DESC) WHERE purged_at IS NULL;
CREATE INDEX idx_jobs_guest ON jobs(guest_id) WHERE owner_user_id IS NULL AND purged_at IS NULL;
CREATE INDEX idx_jobs_expire ON jobs(expires_at) WHERE purged_at IS NULL;
```

```sql
-- 6. 页级路由与计费明细表（精确核算每页 0 / 1 / 2 点与失败退点）
CREATE TABLE job_pages (
    job_id          UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    page_index      INTEGER NOT NULL,
    route_channel   VARCHAR(24) NOT NULL,              -- native_vector | ocr_inpainted | bypass_clean | bypass_visual
    credit_cost     SMALLINT NOT NULL CHECK (credit_cost IN (0, 1, 2)),
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','previewed','translated','failed')),
    qa_metrics      JSONB,                             -- min_font_scale, overflow_blocks, ghost_chars
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, page_index)
);

-- 7. PostgreSQL 原生异步任务队列（零 Redis，支持快慢车道与租约自愈）
CREATE TABLE task_queue (
    id              BIGSERIAL PRIMARY KEY,
    queue_name      VARCHAR(24) NOT NULL CHECK (queue_name IN ('fast_preview','full_job','export')),
    job_id          UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    task_type       VARCHAR(32) NOT NULL,              -- 'preview_3p' | 'translate_full' | 'retranslate_page' | 'export_pdf'
    priority        SMALLINT NOT NULL DEFAULT 10,      -- 越大越优先（fast_preview=100, full_job=10）
    status          VARCHAR(16) NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued','running','succeeded','failed','dead')),
    attempts        SMALLINT NOT NULL DEFAULT 0,
    max_attempts    SMALLINT NOT NULL DEFAULT 3,
    locked_by       VARCHAR(64),
    locked_until    TIMESTAMPTZ,                       -- Worker 每 30s 续约，崩溃后 5m 自动回收
    run_after       TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_error      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_queue_pop ON task_queue(queue_name, priority DESC, id ASC)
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
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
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
```

---

## 四、高并发核心事务规范（绝不超卖、不重入、不僵死）

### 4.1 扣点解锁防超卖（悲观行锁 + `idempotency_key`）
同一用户即使多标签页同时并发狂点「解锁导出」，数据库事务保证**至多成功扣减 1 次**：
```sql
BEGIN;
-- 1) 幂等短路：若该任务目标语种已扣点直接返回
SELECT id FROM credit_ledger WHERE idempotency_key = 'unlock:' || $job_id || ':' || $dst_lang;
-- 2) 锁定用户行，校验余额（并发请求在此排队等待）
SELECT credits_balance FROM users WHERE id = $user_id FOR UPDATE;
-- 余额 < required_credits -> ROLLBACK 并返 HTTP 402
-- 3) 扣减余额 + 写不可变流水 + 解锁任务 + 写入 full_job 队列（同事务原子提交）
UPDATE users SET credits_balance = credits_balance - $cost, updated_at = now() WHERE id = $user_id
  RETURNING credits_balance INTO $new_balance;
INSERT INTO credit_ledger(user_id, delta, balance_after, tx_type, idempotency_key, ref_job_id)
  VALUES ($user_id, -$cost, $new_balance, 'unlock_deduct', 'unlock:' || $job_id || ':' || $dst_lang, $job_id);
UPDATE jobs SET unlocked_at = now(), charged_credits = $cost, status = 'translating' WHERE id = $job_id;
INSERT INTO task_queue(queue_name, job_id, task_type, priority, payload)
  VALUES ('full_job', $job_id, 'translate_full', 10, $payload);
COMMIT;
```

### 4.2 MoR 支付 Webhook 严格幂等入账
1. 必须先验签（HMAC-SHA256 + 防重放时间戳）；
2. 事务内锁定订单：`SELECT * FROM payment_orders WHERE id = $order_id FOR UPDATE`；
3. 若 `status = 'paid'` 直接返 `200 OK`；否则置 `status = 'paid'`、递增 `users.credits_balance`、插入 `credit_ledger(idempotency_key = 'order:' || provider_order_id)`；若订单绑定了待解锁 `ref_job_id` 且余额已够，前端轮询到 `paid` 后自动续跑解锁。

### 4.3 Worker 无锁冲突抢单与崩溃自愈
```sql
WITH next_task AS (
  SELECT id FROM task_queue
  WHERE queue_name = $queue AND status = 'queued' AND run_after <= now()
  ORDER BY priority DESC, id ASC
  FOR UPDATE SKIP LOCKED
  LIMIT 1
)
UPDATE task_queue t
SET status = 'running', attempts = attempts + 1,
    locked_by = $worker_id, locked_until = now() + INTERVAL '5 minutes', updated_at = now()
FROM next_task WHERE t.id = next_task.id
RETURNING t.*;
```
- **心跳与僵死回收**：Worker 独立后台协程每 30 秒续约 `locked_until`；每 60 秒扫一次 `status='running' AND locked_until < now()`，未超 `max_attempts` 则回滚 `queued` 重试，超限置 `dead` 并自动调用退点流水。

---

## 五、相对现网 `app.py` 的商业化 API 增量清单

| 分组 | 新增 / 改造接口 | 核心职责 |
| :--- | :--- | :--- |
| **认证与认领** | `POST /api/v1/auth/magic-link` · `GET /api/v1/auth/google/callback` · `GET /api/v1/auth/me` · `POST /api/v1/auth/logout` | 会话 Cookie 鉴权；登录成功自动认领同 `guest_id` 下所有未归属任务 |
| **点数与支付** | `GET /api/v1/billing/summary` · `POST /api/v1/billing/checkout` · `POST /api/v1/webhooks/payment` | 查余额/流水、创建 MoR 收银台订单、Webhook 幂等入账 |
| **任务商业改造** | `POST /api/v1/jobs`（改入 `fast_preview` 队列）· `POST /api/v1/jobs/{id}/unlock` · `GET /api/v1/jobs/{id}/pages/{p}/image`（未解锁强制叠印防截屏水印）· `POST /api/v1/jobs/{id}/export`（未解锁返 `402`） | 补齐水印防白嫖、原子扣点解锁、失败页自动退点与 `DELETE` 物理粉碎 |
| **运维后台** | `GET/POST /api/v1/admin/orders` · `POST /api/v1/admin/users/{id}/credits` · `GET /api/v1/admin/funnel` | 仅 `role='admin'` 可调，全量写 `audit_logs` |
