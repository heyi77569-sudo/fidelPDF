"""L4 Multi-User Backend Concurrency Load Test (docs/03_TESTING_AND_LOAD.md §4).

Run against an isolated staging stack with Mock RTT LLM enabled:
  pip install locust
  locust -f tests/load/locustfile.py --headless -u 20 -r 4 -t 5m --host http://127.0.0.1:8080 --csv=load_report
"""

from __future__ import annotations

import io
import os
import uuid
from pathlib import Path

import pikepdf


def build_synthetic_pdf_bytes(num_pages: int = 5) -> bytes:
    """Generate a valid minimal multi-page PDF in memory for reproducible load testing."""
    buf = io.BytesIO()
    with pikepdf.Pdf.new() as pdf:
        for _ in range(max(1, int(num_pages))):
            pdf.add_blank_page(page_size=(595.0, 842.0))
        pdf.save(buf)
    return buf.getvalue()


def load_sample_pdf(env_var: str, fallback_pages: int) -> bytes:
    override = (os.getenv(env_var) or "").strip()
    if override and Path(override).is_file():
        return Path(override).read_bytes()
    return build_synthetic_pdf_bytes(fallback_pages)


try:
    from locust import HttpUser, between, task

    _FAST_PDF = load_sample_pdf("FIDELPDF_LOAD_FAST_PDF", fallback_pages=5)
    _HEAVY_PDF = load_sample_pdf("FIDELPDF_LOAD_HEAVY_PDF", fallback_pages=20)

    class FastPreviewUser(HttpUser):
        """S1 & S2: New SEO visitors uploading 5-page PDFs for watermarked 3-page fast preview."""

        weight = 6
        wait_time = between(1.0, 3.0)

        def on_start(self) -> None:
            self.guest_id = str(uuid.uuid4())
            self.headers = {"X-Fidel-Guest-Id": self.guest_id}
            self.last_job_id: str | None = None

        @task(4)
        def upload_fast_preview(self) -> None:
            # Rotate guest_id after 2 previews so load test measures server concurrency (not 429)
            self.headers["X-Fidel-Guest-Id"] = str(uuid.uuid4())
            with self.client.post(
                "/api/v1/jobs",
                files={"file": ("fast_5p.pdf", _FAST_PDF, "application/pdf")},
                data={"dst_lang": "zh", "preset": "legal", "source_slug": "translate-legal-document"},
                headers=self.headers,
                name="POST /api/v1/jobs [fast_5p]",
                catch_response=True,
            ) as resp:
                if resp.status_code == 200:
                    self.last_job_id = resp.json().get("job_id")
                    resp.success()
                elif resp.status_code == 429:
                    resp.success()  # Expected if guest quota hit intentionally
                else:
                    resp.failure(f"Unexpected status {resp.status_code}: {resp.text[:160]}")

        @task(2)
        def check_health_and_packs(self) -> None:
            self.client.get("/api/v1/healthz", name="GET /api/v1/healthz")
            self.client.get("/api/v1/billing/packs", name="GET /api/v1/billing/packs")

    class HeavyScanUser(HttpUser):
        """S2: Heavy 20-page image/scan uploads saturating worker-heavy & vision-svc normal queue."""

        weight = 1
        wait_time = between(4.0, 8.0)

        @task
        def upload_heavy_doc(self) -> None:
            headers = {"X-Fidel-Guest-Id": str(uuid.uuid4())}
            self.client.post(
                "/api/v1/jobs",
                files={"file": ("heavy_20p.pdf", _HEAVY_PDF, "application/pdf")},
                data={"dst_lang": "zh", "translate_images": "true", "source_slug": "translate-large-pdf"},
                headers=headers,
                name="POST /api/v1/jobs [heavy_20p]",
            )

    class CanvasReadUser(HttpUser):
        """S3: Concurrent public SEO catalog + billing/health read pressure."""

        weight = 3
        wait_time = between(0.5, 1.5)

        @task(3)
        def fetch_public_seo_scenarios(self) -> None:
            self.client.get("/api/v1/public/seo/scenarios", name="GET /api/v1/public/seo/scenarios")

        @task(2)
        def fetch_packs_with_deficit(self) -> None:
            self.client.get(
                "/api/v1/billing/packs?required_credits=45&balance=5",
                name="GET /api/v1/billing/packs?deficit",
            )
except ImportError:  # Allow unit tests to import PDF helpers when locust isn't installed locally
    pass
