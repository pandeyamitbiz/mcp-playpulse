"""A small authorized HTTP client for Google REST APIs, with readable errors."""

from __future__ import annotations

from typing import Any

import requests
from google.auth.transport.requests import AuthorizedSession

from playpulse.auth import ALL_SCOPES, CredentialsProvider


class PlayPulseError(Exception):
    """An error with a message meant for the person using Claude."""


_HINTS = {
    401: "The credentials were rejected. Check that the service account key file is valid and not deleted.",
    403: (
        "Permission denied. Check that (1) the API is enabled in the service account's Google Cloud "
        "project, and (2) the service account is invited in Play Console > Users and permissions "
        "with access to this app (and, for report files, 'View app information and download bulk reports')."
    ),
    404: "Not found. Check the package name, bucket name or file path.",
    429: "Google's rate limit was hit. Wait a minute and try again.",
}


class GoogleHttp:
    def __init__(self, provider: CredentialsProvider, timeout: float = 60.0, session: requests.Session | None = None):
        self._provider = provider
        self._timeout = timeout
        self._session = session

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            try:
                creds = self._provider.get_credentials(ALL_SCOPES)
            except Exception as exc:  # missing file, bad JSON, no ADC configured...
                raise PlayPulseError(
                    f"Could not load Google credentials ({exc}). Set PLAYPULSE_CREDENTIALS to the path of "
                    "your service account JSON key. See the README for setup."
                ) from exc
            self._session = AuthorizedSession(creds)
        return self._session

    def request(self, method: str, url: str, *, params: dict | None = None, json: Any = None, raw: bool = False) -> Any:
        try:
            resp = self.session.request(method, url, params=params, json=json, timeout=self._timeout)
        except requests.RequestException as exc:
            raise PlayPulseError(f"Could not reach Google ({exc.__class__.__name__}: {exc}).") from exc
        if resp.status_code >= 400:
            raise PlayPulseError(_describe_error(resp))
        if raw:
            return resp.content
        if not resp.content:
            return {}
        return resp.json()

    def get(self, url: str, params: dict | None = None) -> Any:
        return self.request("GET", url, params=params)

    def post(self, url: str, json: Any = None, params: dict | None = None) -> Any:
        return self.request("POST", url, params=params, json=json)

    def delete(self, url: str) -> Any:
        return self.request("DELETE", url)

    def download(self, url: str, params: dict | None = None) -> bytes:
        return self.request("GET", url, params=params, raw=True)


def _describe_error(resp: requests.Response) -> str:
    message = ""
    try:
        body = resp.json()
        message = body.get("error", {}).get("message", "") if isinstance(body, dict) else ""
    except ValueError:
        message = resp.text[:300]
    hint = _HINTS.get(resp.status_code, "")
    parts = [f"Google API error {resp.status_code}"]
    if message:
        parts.append(f": {message}")
    if hint:
        parts.append(f" Hint: {hint}")
    return "".join(parts)
