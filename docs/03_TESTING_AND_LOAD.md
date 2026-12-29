# FidelPDF 自动化测试与并发压测体系（V1.0）

> **隶属总纲**：[00_MASTER_PLAN.md](./00_MASTER_PLAN.md) ｜ **现网实测基线**：`49` 个 pytest 测试文件（`407` 个收集用例）+ `28` 份 Golden 真实样卷 + Next.js `53/53` 静态构建。

---

## 一、五层全链路自动化测试金字塔

| 层级 | 测试类型 | 当前状态 | 执行入口 / 目标落位 | 核心验证目标 |
| :---: | :--- | :---: | :--- | :--- |
| **L1** | **引擎单测与 API 契约** | ✅ 已完备（407 用例） | `./scripts/gate.sh l1` (`pytest -q`) | Pass 0～9 算法、字体/红章/OCR/字号求解、单机 API 契约 |
| **L2** | **Golden 视觉与排版门禁** | ✅ 已完备（28 样卷） | `./scripts/gate.sh l2` / `l2-only` | 覆盖 `FIX-001`～`FIX-081` 真实 PDF，防质量退化 |
| **L3** | **商业账本与并发安全测试** | 🚧 V1.0 必补 | `tests/test_billing_concurrency.py` | 真实 PostgreSQL 并发扣点防超卖、Webhook 幂等、水印防白嫖、僵死任务退点 |
| **L4** | **多用户后端并发压测** | 🚧 V1.0 必补 | `tests/load/locustfile.py` | 快慢车道抗阻塞、SSE 首包延迟、PDFium/ONNX 内存稳态与零 OOM |
| **L5** | **前端 E2E 与 SEO 构建门禁** | 🚧 V1.0 必补 | `web/e2e/*.spec.ts` (Playwright) | 40 SEO 页直传 → 3 页水印预览 → 认领登录 → 支付解锁 → 活画布导出 |

---

## 二、L1 & L2：现网核心引擎回归门禁（每次改引擎必跑）

### 2.1 标准执行命令
```bash
# 1. 全量 L1 单元测试（49 文件 / 407 用例，默认 Mock LLM 无需外网）
./scripts/gate.sh l1

# 2. L2 关键单测 + 28 份 Golden 真实样卷门禁（依托本地 TM 缓存快速回归）
./scripts/gate.sh l2
./scripts/gate.sh l2-only

# 3. 修复新样本问题入库后，刷新 Golden 基线
./scripts/gate.sh update-baseline

# 4. 单份 PDF 快速诊断与严格 QA 门禁
fidelpdf inspect sample.pdf
fidelpdf qa sample.pdf --langs zh --provider mock --strict
```

### 2.2 引擎测试硬性纪律（遵守 `GEMINI.md`）
1. **测试隔离红线**：凡断言 Mock LLM 调用次数的用例，必须同时隔离 `FIDELPDF_TM_PATH` 与 `load_dotenv_file`，防止本地 `.env` 的 SQLite TM 缓存掩盖测试结果。
2. **新问题必入 Golden**：每次修复真实 PDF 排版/视觉/翻译缺陷，除记录 [FIX_LOG.md](./FIX_LOG.md) 外，必须把样卷与页码加入 [golden_manifest.json](../corpus/golden_manifest.json) 并跑通 `./scripts/gate.sh l2-only`。
3. **L2 零退化核心指标**：`total_ghost_chars`、`total_layout_overlaps`、`total_rendered_collisions`、`total_width_oob`、`total_fallback_blocks`、`total_tofu_glyphs` 均严格对照 [golden_baseline.json](../corpus/golden_baseline.json) 门禁。

---

## 三、L3：商业化后端并发与资金安全自动化测试（V1.0 必补）

> 在 Docker 启动独立临时 PostgreSQL 测试实例（`pytest-asyncio` + `httpx.AsyncClient`），所有测试**直连真实 PG**，严禁用 SQLite 替代测试行锁与 `SKIP LOCKED`！

| 测试用例组 | 并发/故障构造方式 | 强制通过断言 |
| :--- | :--- | :--- |
| **1. 扣点防超卖并发测试** | 账户初始余额 `15 点`，创建 2 个各需 `10 点` 的任务，使用 `asyncio.gather` **20 个并发请求**同时调 `POST /api/v1/jobs/{id}/unlock` | 仅 **1 个任务** 解锁成功、余额精确等于 `5`；其余分别命中 `idempotency_key` 幂等返回或 `HTTP 402`；恒等式 `users.credits_balance == SUM(credit_ledger.delta)` 成立 |
| **2. Webhook 并发重放幂等** | 同一 `provider_order_id`（\$14.99 / 80 点）并发重放 **10 次**合法签名 Webhook；另测 1 次篡改签名 | 篡改签名返 `401/403`；10 次重放仅入账 **1 次（+80 点）**，`credit_ledger` 仅 1 条记录 |
| **3. 防白嫖水印与导出拦截** | 未解锁任务分别请求 `/pages/0/image` 与 `POST /export`；再解锁后重复请求 | 未解锁 `/export` 必返 `402`；未解锁预览图必带水印标记；解锁后返回干净矢量 PDF 且页数/内容完整 |
| **4. 游客任务无损认领** | 带着 `guest_id` 创建任务并改 1 次活画布块 → 完成登录后调 `/auth/me` 与 `/jobs` | 任务自动过户至 `owner_user_id`，活画布修改完整保留，另一账号访问该 `job_id` 必返 `403/404` |
| **5. 僵死任务自愈与失败退点** | 模拟 Worker 抢单后进程异常崩溃（人工置 `locked_until` 过期）；另测某 2 页翻译抛出异常 | 租约扫表自动回滚重试；超过 `max_attempts=3` 后置 `dead` 并自动写入 `refund_failed_pages` 退回对应点数 |
| **6. 24h 物理粉碎验证** | 置 `expires_at` 过期并触发清理器（及主动调 `DELETE /api/v1/jobs/{id}`） | 本地目录/对象存储前缀（`delete_prefix`）彻底删除、`jobs.purged_at` 写时间戳、后续下载返 `410/404` |
| **7. 多机存储与 `ir_version` 冲突** | 使用 MinIO 模拟 `S3StorageBackend` 跑上传/拉取/回传；另构造双客户端带旧 `ir_version` 并发 `PATCH /ir` | S3 Presigned 读写字节一致；并发旧版本编辑后发者必返 `409 Conflict` 防静默覆盖 |
| **8. `SIGTERM` 优雅缩容与跨机接管** | 向正在跑任务的 Worker A 发 `SIGTERM`（或 `SIGKILL` 模拟宕机），同时保留 Worker B 在线 | `SIGTERM` 后 Worker A 置 `draining` 完成当前页释放退出；`SIGKILL` 90s 租约到期后由 Worker B 按页断点接管跑通，**0 重复扣点**、已译页不重调 LLM |
| **9. 网络分区脑裂与 Fencing 护栏** | ① 并发重复提交同文档同类任务；② 模拟 Worker A(`token=1`) 失联超 90s 后 Worker B(`token=2`) 接管并提交 `active_run_token=2`，再放行 Worker A 延迟写库与写 `runs/1/`；③ 另测 JWT 过期静默刷新与 `token_version` 吊销 | ① `uniq_active_task_per_job` 拦下重复入队；② Worker A 触发本地 80s 看门狗自停，强制复活写 DB 返回 0 行抛 `LeaseLostError`，`active_run_token` 仍为 `2` 零文件覆盖；③ 旧 Refresh Token 吊销后必返 `401` |
| **10. SSE `LISTEN` 强杀断链自愈（必测）** | 保持 2 条活跃 SSE 流期间，在 PG 执行 `SELECT pg_terminate_backend(pid)` 强杀 `api` 唯一 `LISTEN` 连接，同时 Worker 连续写入 5 条 `job_events` | `PostgresEventBus` `≤ 2s` 自动重连并广播 `_CATCHUP` 哨兵；两条在线 SSE 自动从 `job_events` 补齐断链期间全部 5 条事件，**0 丢消息、0 重复、0 乱序** |
| **11. 部署开关与接口契约测试** | ① `FIDELPDF_DEPLOY_MODE=cluster` 下故意缺省 `S3_BUCKET` 或 `FIDELPDF_VISION_ENDPOINT` 启动；② 对 `LocalStorage`/`S3Storage(MinIO)`、`LocalVision`/`HttpVision(vision-svc)` 跑参数化契约测试 | ① 缺失必填项启动期 `fail-fast` 拒启；② 同一接口的不同实现行为 100% 等价，`vision-svc` 超时能按退避重试不崩溃 |
| **12. 多 API 游客限流与恶意文件拦截** | ① 同一 `guest_id` / `client_ip_hash` 跨 2 个 `api` 进程 24h 内发起 4 次免费预览；② 上传 `> 100MB`、`> 300页` 或伪造后缀畸形 PDF | ① 第 4 次必返 `HTTP 429`（PG 共享计数一致）；② 恶意/超限文件在入口秒拒 `400/413`，**绝不进入 `task_queue`** |

---

## 四、L4：多用户后端并发压测方案（Locust + Docker 靶机）

> **压测原则**：压测阶段使用**可控延迟 Mock LLM Provider**（模拟 `800ms～2000ms` 网络 RTT，避免烧真实 LLM 费用且可精准复现长连接排队），但 **PDF 解析、RapidOCR、PP-DocLayoutV3、PDFium 渲染、PostgreSQL 队列与扣点全走真实链路**！

### 4.1 五组核心压测场景与生产 SLA 门槛（基线环境：4 vCPU / 8 GB Docker Compose）

| 场景编号 | 压测负载模型 | 核心观测指标 | 上线强制 SLA 门槛 |
| :---: | :--- | :--- | :--- |
| **S1：快启并发峰值** | 20 个并发虚拟用户，持续 5 分钟上传 5～15 页矢量 PDF，建立 SSE 监听前 3 页就绪 | `POST /jobs` 延迟、SSE 首事件延迟、前 3 页就绪时间、HTTP 错误率 | `POST /jobs` P95 `< 300ms`<br>SSE 首事件 P95 `< 500ms`<br>前 3 页就绪 P95 `< 8s`<br>5xx 错误率 `= 0%` |
| **S2：快慢车道抗阻塞**（关键） | 先打入 **4 个 60 页扫描件**把 `worker-heavy` 与 `vision-svc` 跑满，同时并发进 **10 个新访客**上传 5 页文档（含扫描件） | `worker-fast` 是否被重扫描件拖垮、`vision-svc` `priority=high` 插队延迟、各容器内存 | 新访客前 3 页就绪 P95 `< 10s`<br>`vision-svc` 高优插队排队 `< 3s`、RSS `< 1.5 GB`<br>`api` RSS `< 400 MB`、零 OOM/断流 |
| **S3：活画布高频微调** | 30 个并发用户对已解析任务持续发 `PATCH /ir` + `GET /pages/{p}/image` | `PATCH /ir` 乐观锁写入 P95、Worker 预渲染 PNG 缓存命中率、`api` 实时 `PDFIUM_LOCK` 触发率 | `PATCH /ir` P95 `< 150ms`<br>预渲染 PNG 缓存命中 `> 95%`（`< 50ms`）<br>`api` 热路径近似零触发 `PDFIUM_LOCK` |
| **S4：2 小时混合浸泡** | 持续 2 小时按真实漏斗配比跑（上传 60% / 画布微调 25% / 解锁导出 10% / 删除粉碎 5%） | PG 连接池使用率、Worker RSS 曲线、磁盘临时空间回收 | PG 活跃连接无泄漏；Worker 经 `max_tasks_per_child=25` 回收呈锯齿稳态不爬坡；无孤儿 `.tmp` 文件 |
| **S5：多机 Worker 弹性扩容与宕机压测** | 1 台控制面 + 2 台独立 Worker 机（接 MinIO/R2）跑 40 并发上传；运行中动态加第 3 台 Worker 机并强杀其中 1 台 | 横向吞吐线性度、跨机 SSE 推送延迟（单连接 `LISTEN`）、宕机任务接管耗时 | 吞吐随 Worker 核数近似线性提升（≥ 1.7×/双倍机）；500 并发 SSE 下 `api` 仅占 2 条 PG `LISTEN` 连接；宕机任务 **≤ 90s** 内由存活机断点接管零丢单零脑裂覆盖 |

### 4.2 压测脚手架规划（`tests/load/`）
- `tests/load/locustfile.py`：定义 `FastPreviewUser`、`HeavyScanUser`、`CanvasEditUser` 三个用户类，复用 `corpus/` 中精选 5 页矢量、15 页画册与 20 页扫描样卷；
- 采集脚本配合 `docker stats --no-stream` 每 5 秒采样各容器 CPU/内存，压测结束输出 CSV + 峰值报告；
- **执行示例**：
  ```bash
  # 在隔离压测环境启用 Mock RTT LLM 后执行 S2 混合并发压测
  locust -f tests/load/locustfile.py --headless -u 20 -r 4 -t 5m --host http://127.0.0.1:8080 --csv=load_report
  ```

---

## 五、L5：前端 Playwright E2E 与 CI/CD 自动化门禁

### 5.1 前端构建与 E2E 必测清单（`web/`）
1. **静态类型与 SEO 构建门禁**：每次前端变更必跑 `npm run typecheck && npm run build`，校验 **53/53**（含 40 个 SEO 场景页）全绿、`sitemap.xml` / `robots.txt` / JSON-LD 无缺失。
2. **Playwright 6 条核心商业 E2E（`web/e2e/`）**：
   - `seo-upload-handoff.spec.ts`：从 `/translate-legal-document` 直传 PDF → 自动跳 `/app` 并继承 `preset=legal`；
   - `watermark-paywall.spec.ts`：未登录查看前 3 页带水印预览 + 拖动画布块 → 点导出被拦截弹出登录与充值窗；
   - `guest-claim-checkout.spec.ts`：完成测试登录认领游客任务 → 触发 Mock Webhook 入账 80 点 → 解锁导出无水印 PDF 并核验余额精确扣减；
   - `canvas-free-reexport.spec.ts`：已解锁文档改字并切换 `dual_side` 重新导出 → 校验余额 **0 扣减**；
   - `instant-shred.spec.ts`：点击「立即物理销毁」→ 历史列表移除且重新打开返回失效态；
   - `i18n-redirects.spec.ts`：校验 4 语种路由切换及 `/translate-bank-statement-pdf -> /translate-bank-statement` 的 `301` 跳转。

### 5.2 GitHub Actions 分层触发策略（`.github/workflows/ci.yml`）

| 触发时机 | 自动执行门禁 | 预计耗时 |
| :--- | :--- | :---: |
| **每次 Push / PR** | ① 引擎 `L1`（`pytest -q`）<br>② 商业后端 `L3`（临时 PG 容器跑 12 组账本/并发/契约单测）<br>③ 前端 `npm run typecheck && npm run build` | ~3～5 分钟 |
| **合并主干 / 发版前** | ① GitHub Actions 跑 `L5 Playwright E2E`；<br>② **本地或自托管 Runner（拉私有语料缓存）强跑 `L2 Golden 28 样卷门禁`**，不把大体积业务样卷硬塞进云端公共构建缓存 | ~8～12 分钟 |
| **大改并发/部署架构前** | 手动触发 `L4 Locust 压测`（在独立压测 VPS 执行，记录基线） | 5～15 分钟（浸泡 2h） |
