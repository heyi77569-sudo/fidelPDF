"""FidelPDF commercial SaaS platform layer (strictly unidirectional: platform -> core).

Core PDF translation engine (`fidelpdf.cli`, `fidelpdf.pipeline`, `fidelpdf.passes`, ...)
must NEVER import from `fidelpdf.platform`.
"""

from fidelpdf.platform.config import (
    DeployMode,
    PlatformConfigError,
    PlatformSettings,
    load_platform_settings,
)
from fidelpdf.platform.ids import new_uuid7, uuid7_timestamp_ms
from fidelpdf.platform.pricing import (
    CREDIT_PACK_SKUS,
    CreditPackSku,
    compute_page_credit_cost,
    get_sku,
    recommend_sku_for_deficit,
    summarize_page_costs,
)

__all__ = [
    "CREDIT_PACK_SKUS",
    "CreditPackSku",
    "DeployMode",
    "PlatformConfigError",
    "PlatformSettings",
    "compute_page_credit_cost",
    "get_sku",
    "load_platform_settings",
    "new_uuid7",
    "recommend_sku_for_deficit",
    "summarize_page_costs",
    "uuid7_timestamp_ms",
]
