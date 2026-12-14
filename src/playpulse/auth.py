"""Pluggable credentials.

Play Pulse talks to Google APIs through a `CredentialsProvider`. Running locally, that is
a service account key (or Application Default Credentials). A hosted, multi-user version
can plug in a provider that returns each user's OAuth credentials instead, without touching
the API clients or tools.
"""

from __future__ import annotations

from typing import Protocol, Sequence

import google.auth
from google.auth.credentials import Credentials
from google.oauth2 import service_account

ANDROID_PUBLISHER_SCOPE = "https://www.googleapis.com/auth/androidpublisher"
REPORTING_SCOPE = "https://www.googleapis.com/auth/playdeveloperreporting"
STORAGE_READ_SCOPE = "https://www.googleapis.com/auth/devstorage.read_only"

ALL_SCOPES: tuple[str, ...] = (ANDROID_PUBLISHER_SCOPE, REPORTING_SCOPE, STORAGE_READ_SCOPE)


class CredentialsProvider(Protocol):
    def get_credentials(self, scopes: Sequence[str]) -> Credentials: ...


class ServiceAccountProvider:
    """Credentials from a service account JSON key file."""

    def __init__(self, key_file: str):
        self.key_file = key_file

    def get_credentials(self, scopes: Sequence[str]) -> Credentials:
        return service_account.Credentials.from_service_account_file(self.key_file, scopes=list(scopes))


class ApplicationDefaultProvider:
    """Application Default Credentials (gcloud auth application-default login, or a GCE/Cloud Run identity)."""

    def get_credentials(self, scopes: Sequence[str]) -> Credentials:
        creds, _ = google.auth.default(scopes=list(scopes))
        return creds


class StaticProvider:
    """Wraps ready-made credentials. Used by tests and by hosts that do their own OAuth."""

    def __init__(self, credentials: Credentials):
        self.credentials = credentials

    def get_credentials(self, scopes: Sequence[str]) -> Credentials:
        return self.credentials


def provider_from_settings(credentials_file: str | None) -> CredentialsProvider:
    if credentials_file:
        return ServiceAccountProvider(credentials_file)
    return ApplicationDefaultProvider()
