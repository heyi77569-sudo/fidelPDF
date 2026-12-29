"""Unit tests for platform foundation: core isolation, UUIDv7, single deploy switch, pricing, DDL."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from fidelpdf.platform.adapters.storage import LocalStorageBackend, S3StorageBackend
from fidelpdf.platform.adapters.vision_client import HttpVisionProvider, LocalVisionProvider
from fidelpdf.platform.config import PlatformConfigError, load_platform_settings
from fidelpdf.platform.container import AppContainer
from fidelpdf.platform.db.models import Base
from fidelpdf.platform.ids import new_uuid7, uuid7_timestamp_ms
from fidelpdf.platform.pricing import (
    CREDIT_PACK_SKUS,
    compute_page_credit_cost,
    get_sku,
    recommend_sku_for_deficit,
    summarize_page_costs,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CORE_ROOT = REPO_ROOT / "src" / "fidelpdf"
FORBIDDEN_CORE_IMPORTS = frozenset(
    {"fidelpdf.platform", "sqlalchemy", "asyncpg", "alembic", "jwt", "boto3", "botocore"}
)


def test_core_engine_has_zero_saas_imports() -> None:
    """Enforce unidirectional boundary: minimal core engine MUST never import platform/SaaS deps."""
    violations: list[str] = []
    for py_file in CORE_ROOT.rglob("*.py"):
        if "platform" in py_file.relative_to(CORE_ROOT).parts:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_pkg = alias.name.split(".")[0]
                    if alias.name.startswith("fidelpdf.platform") or root_pkg in FORBIDDEN_CORE_IMPORTS:
                        violations.append(f"{py_file.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                root_pkg = node.module.split(".")[0]
                if node.module.startswith("fidelpdf.platform") or root_pkg in FORBIDDEN_CORE_IMPORTS:
                    violations.append(f"{py_file.name}: from {node.module}")
    assert violations == [], f"Core engine polluted with SaaS imports: {violations}"


def test_uuid7_rfc9562_format_and_strict_monotonicity() -> None:
    ids = [new_uuid7() for _ in range(5000)]
    for uid in ids:
        assert uid.version == 7
        assert ((uid.int >> 62) & 0x3) == 0x2  # RFC 9562 variant 10xx
        assert uuid7_timestamp_ms(uid) > 1_700_000_000_000
    # Strict monotonic ordering across rapid burst (prevents B-Tree random page splits)
    assert all(ids[i].int < ids[i + 1].int for i in range(len(ids) - 1))


def test_deploy_mode_standalone_defaults_and_wiring(tmp_path: Path) -> None:
    settings = load_platform_settings(
        {
            "FIDELPDF_WORKSPACE_ROOT": str(tmp_path),
            "JWT_SECRET": "a" * 40,
        }
    )
    assert settings.deploy_mode == "standalone"
    assert settings.storage_kind == "local"
    assert settings.uses_presigned_urls is False
    assert settings.effective_listen_url.startswith("postgresql://")

    container = AppContainer.from_settings(settings)
    assert isinstance(container.storage, LocalStorageBackend)
    assert isinstance(container.vision, LocalVisionProvider)


def test_deploy_mode_cluster_fail_fast_and_wiring() -> None:
    # Missing S3 & vision endpoint must fail-fast in cluster mode
    incomplete = load_platform_settings(
        {
            "FIDELPDF_DEPLOY_MODE": "cluster",
            "JWT_SECRET": "b" * 40,
        }
    )
    with pytest.raises(PlatformConfigError) as exc_info:
        incomplete.validate_for_runtime()
    msg = str(exc_info.value)
    assert "S3_BUCKET" in msg
    assert "FIDELPDF_VISION_ENDPOINT" in msg

    # Complete cluster config wires S3StorageBackend + HttpVisionProvider via single switch
    complete = load_platform_settings(
        {
            "FIDELPDF_DEPLOY_MODE": "cluster",
            "JWT_SECRET": "c" * 40,
            "S3_ENDPOINT_URL": "https://acct.r2.cloudflarestorage.com",
            "S3_BUCKET": "fidelpdf-jobs",
            "S3_ACCESS_KEY_ID": "key",
            "S3_SECRET_ACCESS_KEY": "secret",
            "FIDELPDF_VISION_ENDPOINT": "http://vision-svc:8001",
        }
    )
    assert complete.storage_kind == "s3"
    assert complete.uses_presigned_urls is True
    container = AppContainer.from_settings(complete, s3_client=object())
    assert isinstance(container.storage, S3StorageBackend)
    assert isinstance(container.vision, HttpVisionProvider)


def test_config_rejects_invalid_mode_and_broken_watchdog_margin() -> None:
    with pytest.raises(PlatformConfigError):
        load_platform_settings({"FIDELPDF_DEPLOY_MODE": "hybrid"})

    bad = load_platform_settings({"JWT_SECRET": "x" * 40})
    bad.local_watchdog_seconds = 90  # must be strictly < lease_seconds (90)
    with pytest.raises(PlatformConfigError, match="local_watchdog_seconds"):
        bad.validate_for_runtime()


def test_option_b_pricing_skus_and_deficit_recommendation() -> None:
    assert [s.sku for s in CREDIT_PACK_SKUS] == ["pack_starter_15", "pack_pro_80", "pack_studio_350"]
    assert get_sku("pack_starter_15").amount_cents == 499
    assert get_sku("pack_pro_80").amount_cents == 1499
    assert get_sku("pack_studio_350").amount_cents == 4900

    # Smart SKU boundaries per 01_PRODUCT_DESIGN.md §5
    assert recommend_sku_for_deficit(required_credits=10, current_balance=0).sku == "pack_starter_15"
    assert recommend_sku_for_deficit(required_credits=20, current_balance=5).sku == "pack_starter_15"
    assert recommend_sku_for_deficit(required_credits=21, current_balance=5).sku == "pack_pro_80"
    assert recommend_sku_for_deficit(required_credits=85, current_balance=5).sku == "pack_pro_80"
    assert recommend_sku_for_deficit(required_credits=86, current_balance=5).sku == "pack_studio_350"


def test_transparent_page_credit_cost_rules() -> None:
    assert compute_page_credit_cost("native_vector", has_translatable_blocks=False) == 0
    assert compute_page_credit_cost("native_vector", translate_images=False) == 1
    assert compute_page_credit_cost("native_vector", translate_images=True) == 2
    assert compute_page_credit_cost("ocr_inpainted") == 2
    assert compute_page_credit_cost("bypass_visual") == 2
    assert compute_page_credit_cost("bypass_clean") == 1

    summary = summarize_page_costs([0, 1, 1, 2, 2, 2])
    assert summary == {"total_credits": 8, "blank_pages": 1, "vector_pages": 2, "vision_pages": 3}


def test_all_13_pg_tables_and_alembic_sql_compile_cleanly() -> None:
    expected_tables = {
        "users",
        "refresh_tokens",
        "email_otp_codes",
        "payment_orders",
        "credit_ledger",
        "jobs",
        "job_pages",
        "task_queue",
        "job_events",
        "glossaries",
        "audit_logs",
        "worker_heartbeats",
        "seo_scenarios",
    }
    assert set(Base.metadata.tables.keys()) == expected_tables

    dialect = postgresql.dialect()
    compiled_ddls: list[str] = []
    for table in Base.metadata.sorted_tables:
        compiled_ddls.append(str(CreateTable(table).compile(dialect=dialect)))
        for idx in table.indexes:
            compiled_ddls.append(str(CreateIndex(idx).compile(dialect=dialect)))
    full_ddl = "\n".join(compiled_ddls)
    assert "uniq_active_task_per_job" in full_ddl
    assert "uuid_generate_v7()" in full_ddl
    assert "CITEXT" in full_ddl
    assert "idx_seo_published" in full_ddl

    # Verify Alembic 0001 initial migration generates valid offline SQL without errors
    cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(cfg, "head", sql=True)
    command.downgrade(cfg, "head:base", sql=True)
