"""Unit tests validating production Compose topologies, Caddyfile, Dockerfiles, env template & load helpers."""

from __future__ import annotations

import io
from pathlib import Path

import pikepdf
import yaml

from fidelpdf.platform.config import load_platform_settings
from tests.load.locustfile import build_synthetic_pdf_bytes

REPO_ROOT = Path(__file__).resolve().parents[1]


def _parse_dotenv_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def test_compose_control_and_worker_invariants() -> None:
    control = yaml.safe_load((REPO_ROOT / "docker-compose.control.yml").read_text(encoding="utf-8"))
    worker = yaml.safe_load((REPO_ROOT / "docker-compose.worker.yml").read_text(encoding="utf-8"))

    # Expected services
    assert set(control["services"].keys()) == {"caddy", "web", "api", "postgres"}
    assert set(worker["services"].keys()) == {"vision-svc", "worker-fast", "worker-heavy"}

    # Every service MUST have bounded json-file log rotation (prevents disk exhaustion)
    for cfg in (control, worker):
        for name, svc in cfg["services"].items():
            log = svc.get("logging") or {}
            assert log.get("driver") == "json-file", f"{name} missing json-file logging"
            assert (log.get("options") or {}).get("max-size") == "50m", f"{name} missing max-size"
            assert (log.get("options") or {}).get("max-file") == "3", f"{name} missing max-file"

    # PostgreSQL MUST NOT bind public 5432 by default
    assert "ports" not in control["services"]["postgres"]

    # API MUST disable ONNX and support graceful shutdown + deep /healthz
    api_svc = control["services"]["api"]
    assert api_svc["environment"]["FIDELPDF_VISION_OCR"] == "0"
    assert api_svc["environment"]["FIDELPDF_VISION_LAYOUT"] == "0"
    assert "--timeout-graceful-shutdown" in api_svc["command"]
    assert "healthcheck" in api_svc

    # worker.yml MUST declare workspaces_data independently for remote cluster nodes
    assert "workspaces_data" in (worker.get("volumes") or {})
    assert "healthcheck" in worker["services"]["vision-svc"]
    assert worker["services"]["worker-fast"]["stop_grace_period"] == "65s"
    assert worker["services"]["worker-heavy"]["stop_grace_period"] == "65s"


def test_caddyfile_sse_zero_buffer_and_zero_502_draining() -> None:
    txt = (REPO_ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    assert "max_size {$FIDELPDF_CADDY_MAX_BODY:210MB}" in txt
    assert "Strict-Transport-Security" in txt
    assert "X-Content-Type-Options" in txt
    assert "X-Frame-Options" in txt
    assert "header_up X-Real-IP {remote_host}" in txt
    assert "flush_interval -1" in txt
    assert "health_uri /api/v1/healthz" in txt
    assert "lb_try_duration 3s" in txt
    assert "lb_policy uri_hash" in txt


def test_dockerfiles_and_rolling_deploy_script_invariants() -> None:
    backend_df = (REPO_ROOT / "deploy" / "Dockerfile.backend").read_text(encoding="utf-8")
    vision_df = (REPO_ROOT / "deploy" / "Dockerfile.vision").read_text(encoding="utf-8")
    web_df = (REPO_ROOT / "web" / "Dockerfile").read_text(encoding="utf-8")
    rolling = (REPO_ROOT / "scripts" / "deploy_rolling.sh").read_text(encoding="utf-8")
    backup = (REPO_ROOT / "scripts" / "backup_pg.sh").read_text(encoding="utf-8")

    assert "fonts-noto-cjk" in backend_df and ".[saas]" in backend_df and "/data/logs" in backend_df
    assert "PREWARM_ONNX" in vision_df and ".[vision]" in vision_df and "/data/logs" in vision_df
    assert "NEXT_STANDALONE=1" in web_df and ".next/standalone" in web_df

    assert "--no-recreate" in rolling
    assert "SIGTERM" in rolling
    assert 'svc" == "postgres"' in rolling or "postgres" in rolling
    assert "ROLLBACK" in rolling
    assert "pg_dump" in backup and "-Fc" in backup and "RETENTION_DAYS" in backup


def test_env_prod_example_loads_cleanly_in_standalone_and_cluster() -> None:
    env_map = _parse_dotenv_file(REPO_ROOT / ".env.prod.example")
    assert env_map["FIDELPDF_DEPLOY_MODE"] == "standalone"
    assert "STORAGE_BACKEND" not in env_map  # Single switch only!
    assert "FIDELPDF_OPS_SECRET" in env_map
    assert "ADMIN_EMAILS" in env_map

    standalone = load_platform_settings(env_map)
    standalone.validate_for_runtime(require_secrets=True)
    assert standalone.storage_kind == "local"

    cluster_env = {**env_map, "FIDELPDF_DEPLOY_MODE": "cluster"}
    cluster = load_platform_settings(cluster_env)
    cluster.validate_for_runtime(require_secrets=True)
    assert cluster.storage_kind == "s3"


def test_locust_synthetic_pdf_builder_produces_valid_multipage_pdf() -> None:
    raw = build_synthetic_pdf_bytes(num_pages=7)
    assert raw.startswith(b"%PDF-")
    with pikepdf.open(io.BytesIO(raw)) as pdf:
        assert len(pdf.pages) == 7
