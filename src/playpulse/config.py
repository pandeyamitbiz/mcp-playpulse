"""Settings read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    #: Path to a service account JSON key. If unset, Application Default Credentials are used.
    credentials_file: str | None = None
    #: Play reports bucket, e.g. "pubsite_prod_rev_01234567890987654321" (a "gs://" prefix is fine).
    reports_bucket: str | None = None
    #: HTTP timeout in seconds for Google API calls.
    timeout: float = 60.0

    @classmethod
    def from_env(cls) -> "Settings":
        bucket = os.environ.get("PLAYPULSE_REPORTS_BUCKET") or None
        if bucket:
            bucket = bucket.removeprefix("gs://").strip("/")
        return cls(
            credentials_file=os.environ.get("PLAYPULSE_CREDENTIALS")
            or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
            or None,
            reports_bucket=bucket,
            timeout=float(os.environ.get("PLAYPULSE_HTTP_TIMEOUT", "60")),
        )
