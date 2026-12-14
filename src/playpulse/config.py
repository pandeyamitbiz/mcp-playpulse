"""Settings read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _default_admob_token() -> str:
    return str(Path.home() / ".playpulse" / "admob-token.json")


@dataclass(frozen=True)
class Settings:
    #: Path to a service account JSON key. If unset, Application Default Credentials are used.
    credentials_file: str | None = None
    #: Play reports bucket, e.g. "pubsite_prod_rev_01234567890987654321" (a "gs://" prefix is fine).
    reports_bucket: str | None = None
    #: HTTP timeout in seconds for Google API calls.
    timeout: float = 60.0
    #: OAuth client file (Desktop app) used once by `playpulse admob-login`.
    admob_client_secrets: str | None = None
    #: Where the AdMob refresh token is saved and read from.
    admob_token_file: str = field(default_factory=_default_admob_token)
    #: AdMob publisher id (pub-1234567890123456). If unset, the first account the login can see is used.
    admob_publisher_id: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        bucket = os.environ.get("PLAYPULSE_REPORTS_BUCKET") or None
        if bucket:
            bucket = bucket.removeprefix("gs://").strip("/").split("/")[0]
        return cls(
            credentials_file=os.environ.get("PLAYPULSE_CREDENTIALS")
            or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
            or None,
            reports_bucket=bucket,
            timeout=float(os.environ.get("PLAYPULSE_HTTP_TIMEOUT", "60")),
            admob_client_secrets=os.environ.get("PLAYPULSE_ADMOB_CLIENT_SECRETS") or None,
            admob_token_file=os.environ.get("PLAYPULSE_ADMOB_TOKEN") or _default_admob_token(),
            admob_publisher_id=os.environ.get("PLAYPULSE_ADMOB_PUBLISHER_ID") or None,
        )
