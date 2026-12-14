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


# --- AdMob -------------------------------------------------------------------------------
# The AdMob API does not accept service accounts, so AdMob uses OAuth for the person who owns
# the AdMob account. `playpulse admob-login` runs the browser sign-in once and saves a
# refresh token; the server then refreshes access tokens on its own.

ADMOB_SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/admob.readonly",)


class AdMobLoginRequired(Exception):
    pass


class AuthorizedUserFileProvider:
    """OAuth user credentials saved by `playpulse admob-login`."""

    def __init__(self, token_file: str):
        self.token_file = token_file

    def get_credentials(self, scopes: Sequence[str]) -> Credentials:
        import os

        from google.oauth2.credentials import Credentials as UserCredentials

        if not os.path.exists(self.token_file):
            raise AdMobLoginRequired(f"no saved AdMob sign-in at {self.token_file}")
        return UserCredentials.from_authorized_user_file(self.token_file, scopes=list(scopes))


def admob_login(client_secrets_file: str, token_file: str, open_browser: bool = True) -> str:
    """Run the OAuth browser flow for AdMob and save the refresh token. Returns the token path."""
    import os

    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(client_secrets_file, scopes=list(ADMOB_SCOPES))
    creds = flow.run_local_server(port=0, open_browser=open_browser, access_type="offline", prompt="consent")
    os.makedirs(os.path.dirname(os.path.abspath(token_file)), exist_ok=True)
    with open(token_file, "w", encoding="utf-8") as fh:
        fh.write(creds.to_json())
    try:
        os.chmod(token_file, 0o600)
    except OSError:  # Windows
        pass
    return token_file
