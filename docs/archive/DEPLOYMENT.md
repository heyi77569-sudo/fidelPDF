# FidelPDF 部署与运维指南（Deployment Guide）

> 本文档说明 FidelPDF 纯 CPU 生产/本地环境的依赖安装、字体配置、`.env` 密钥配置、Web 工作台启动、`systemd` / Docker 容器化部署、Nginx SSE 代理以及常见运维排查。

---

## 一、运行环境与系统依赖

1. **硬件规格（纯 CPU 零 GPU）**：
   - 推荐 **2 vCPU / 4 GB 内存** 以上（同时运行 RapidOCR + PP-DocLayoutV3 ONNX + 多页面并发翻译时建议 4 vCPU / 8 GB）。
   - 磁盘预留：Python 依赖 + ONNX 模型缓存约 **600 MB**，另按日翻译任务数预留 `workspace/` 临时空间。
2. **Python 版本**：`Python >= 3.11`（已在 Python `3.13.12` 验证通过）。
3. **系统字体安装（消除跨语言导出“豆腐块” `□`）**：
   - **Windows**：自带 `msyh.ttc`（微软雅黑）、`simsun.ttc`（宋体）、`arial.ttf`、`times.ttf`、`cour.ttf`，无需额外安装。
   - **Linux（Ubuntu / Debian）**：强烈建议安装思源 Noto 字体包：
     ```bash
     sudo apt-get update && sudo apt-get install -y \
       fonts-noto-cjk fonts-noto-core fonts-liberation libgl1 libglib2.0-0
     ```
   - **macOS**：自带 PingFang / STHeiti / Songti / Arial Unicode / Times New Roman，开箱可用。

---

## 二、安装与模型预热

```bash
# 1. 创建并激活虚拟环境
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

# 2. 安装引擎包：
#    - 仅原生矢量 PDF: pip install -e .
#    - 完整版（含扫描件 OCR + PP-DocLayoutV3 视觉版面融合，推荐）:
pip install -e ".[vision]"
#    - 开发测试环境:
# pip install -e ".[dev,vision]"
```

**ONNX 模型首启预热（支持内网离线打包）**：
- 首次调用 `RapidOCR` / `rapid_layout` 时，会自动从镜像下载 `PP-OCRv6_det_small.onnx`、`PP-OCRv6_rec_small.onnx` 与 `pp_doc_layoutv3.onnx` 至 `.venv/Lib/site-packages/rapid*/models/`；如部署在完全断网环境，可在构建镜像阶段预跑一次 `fidelpdf inspect` 触发下载并打入镜像层。

---

## 三、环境变量配置（`.env` 模板）

在工作目录放置 `.env`（已被 `.gitignore` 忽略，**严禁将真实 API Key 提交至 Git**）：

```dotenv
# 必填：OpenAI 兼容大模型网关地址、模型与密钥
FIDELPDF_BASE_URL=https://api.example.com/v1
FIDELPDF_API_KEY=your_api_key_here
FIDELPDF_MODEL=deepseek-v4.1-flash

# 可选：网络与 LLM 并发调优
FIDELPDF_TRUST_ENV=0
FIDELPDF_LLM_TIMEOUT=90
FIDELPDF_MAX_CONCURRENCY=8
FIDELPDF_DISABLE_THINKING=1

# 可选：持久化译文库与缓存模式（多次回归省 Token）
# corpus/_cache/tm.sqlite = 启用跨任务复用；off/none/0 = 禁用
FIDELPDF_TM_PATH=off
FIDELPDF_CACHE_MODE=reuse              # reuse | replay | strict

# 可选：视觉通道开关（"1" 启用 / "0" 降级关闭）
FIDELPDF_VISION_OCR=1
FIDELPDF_VISION_LAYOUT=1
FIDELPDF_EMBEDDED_IMAGE_OCR=1

# 可选：全局字号一致性求解（docs/TYPE_SCALE_SOLVER.md）
# legacy = 逐块自动适配（默认）；global = 同角色组共享一个缩放比
FIDELPDF_LAYOUT_ENGINE=legacy
FIDELPDF_FONT_SCALE_SYNC=page          # off | page | doc
FIDELPDF_READABLE_FLOOR_RATIO=0.85
FIDELPDF_READABLE_FLOOR_PT=9.0
FIDELPDF_FONT_SCALE_QUANTILE=0.9       # 1.0 = 所有块都放得下（最保守）
FIDELPDF_TABLE_SIZE_POLICY=preserve    # preserve | unify
```

---

## 四、前端工作台（零构建单文件）

工作台是单文件 `src/fidelpdf/server/static/index.html`，**内联全部 CSS/JS**：无 Node.js、无 npm、无构建步骤，拷贝仓库即可离线运行。

- 设计系统由文件内的 `<style>` 手写维护（设计令牌、组件、动画、响应式断点）；
- 不需要 `frontend/` 工程，也不依赖 Tailwind CLI / 任何 CDN；
- 修改界面 = 直接改 `index.html`，刷新页面即生效。

> 运行期唯一的外部加载是 PDF.js：按「本地 `pdf.mjs` → jsdelivr」两级尝试，失败自动回退 PNG 底图。

---

## 五、服务启动与生产部署方案

### 5.1 命令行批处理与本地 Web 工作台

```bash
# 1. 启动本地 Web 双栏微调工作台
fidelpdf serve --host 127.0.0.1 --port 8000 --workspace-root ./workspace

# 2. 单文件 CLI 翻译（保留 workspace 供后续毫秒级重压）
fidelpdf translate input.pdf --src en --dst zh --preset academic --keep-artifacts ./workspace/demo -o output_zh.pdf

# 3. 仅基于已有工作区重导出左右/交替双语版
fidelpdf render --workspace ./workspace/demo --lang zh --mode dual_side -o output_dual.pdf
```

*(Windows 注意事项：在沙箱/无事件循环权限环境运行异步或 `serve` 服务时，请使用普通本机终端直接启动进程，确保本地回环 `127.0.0.1:8000` 端口对外可达。)*

### 5.2 Linux `systemd` 守护进程示例

```ini
[Unit]
Description=FidelPDF Workbench & Engine API
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/fidelPDF
EnvironmentFile=/opt/fidelPDF/.env
ExecStart=/opt/fidelPDF/.venv/bin/fidelpdf serve --host 127.0.0.1 --port 8000 --workspace-root /var/lib/fidelpdf/workspace
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

### 5.3 Docker 容器化部署（纯 CPU）

```dockerfile
FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-noto-cjk fonts-noto-core fonts-liberation libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[vision]"
EXPOSE 8000
CMD ["fidelpdf", "serve", "--host", "0.0.0.0", "--port", "8000", "--workspace-root", "/data/workspace"]
```

```bash
docker build -t fidelpdf:latest .
docker run -d --name fidelpdf -p 8000:8000 --env-file .env -v fidelpdf_ws:/data/workspace fidelpdf:latest
```

### 5.4 Nginx 反向代理 SSE 关键配置

`/api/v1/jobs/{job_id}/events` 使用 Server-Sent Events 推送逐页进度，代理层必须关闭响应缓冲并调大读取超时：

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 600s;
    client_max_body_size 100m;
}
```

### 5.5 本地 / 私有化大模型部署（零 Token 测试 & 内网离线）

FidelPDF 通过标准 OpenAI `/v1/chat/completions` 协议接入推理服务，可零改动切换本地模型：

1. **macOS（Apple Silicon，如 M4 Pro 24GB）— `mlx-lm`（推荐开发/回归）**：
   ```bash
   # 安装（MIT 协议）
   .venv/bin/pip install mlx-lm

   # 启动本地 OpenAI 兼容服务（示例使用 Qwen3-8B-MLX-4bit）
   .venv/bin/mlx_lm.server \
     --model ~/.cache/fidelpdf_models/Qwen3-8B-MLX-4bit \
     --host 127.0.0.1 --port 11434 \
     --max-tokens 4096 \
     --chat-template-args '{"enable_thinking":false}'
   ```
   对应 `.env` 配置（本地推理建议并发设为 `1~2`，超时调大至 `180`）：
   ```dotenv
   FIDELPDF_BASE_URL=http://127.0.0.1:11434/v1
   FIDELPDF_API_KEY=local
   FIDELPDF_MODEL=/Users/heyi/.cache/fidelpdf_models/Qwen3-8B-MLX-4bit
   FIDELPDF_MAX_CONCURRENCY=2
   FIDELPDF_LLM_TIMEOUT=180
   ```
2. **Linux GPU 服务器（生产私有化）— `vLLM` / `SGLang`（Apache-2.0）**：
   - 24GB 显存（4090 / L4）：推荐 `Qwen2.5-14B` / `Qwen3-14B`（AWQ/FP8），并发 `4~8`；
   - 48GB+ 显存（L40S / A100）：推荐 `Qwen2.5-32B` / `Qwen3-32B`；
   - 建议开启推理引擎的 **Prefix Caching**，配合 Pass 6 的静态 System Prompt 前缀可显著降低首字延迟与显存计算开销。

---

## 六、运维与常见排错

- **工作区磁盘清理**：每个任务在 `workspace/{job_id}/` 下存有原稿、无字底板与 `_render_cache/*.png`，建议生产环境配置定时清理超过 24~72 小时的旧任务目录。
- **单页翻译降级或超时**：检查 `FIDELPDF_LLM_TIMEOUT` 与网关限流策略，必要时将 `FIDELPDF_MAX_CONCURRENCY` 从 `8` 降至 `4`。
- **导出出现方框乱码 `□`**：确认容器/宿主机已安装 `fonts-noto-cjk` 与 `fonts-noto-core`，且日志无字体回退缺失报错。
