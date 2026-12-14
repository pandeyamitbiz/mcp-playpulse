"""A small authorized HTTP client for Google REST APIs, with readable errors."""

from __future__ import annotations

import time
from typing import Any, Sequence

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
    #: Status codes worth retrying: rate limits and transient server errors.
    RETRY_STATUSES = (429, 500, 502, 503, 504)

    def __init__(
        self,
        provider: CredentialsProvider,
        timeout: float = 60.0,
        session: requests.Session | None = None,
        scopes: Sequence[str] = ALL_SCOPES,
        max_retries: int = 3,
        backoff: float = 2.0,
        setup_hint: str = "Set PLAYPULSE_CREDENTIALS to the path of your service account JSON key. See the README for setup.",
    ):
        self._provider = provider
        self._timeout = timeout
        self._session = session
        self._scopes = tuple(scopes)
        self._max_retries = max_retries
        self._backoff = backoff
        self._setup_hint = setup_hint

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            try:
                creds = self._provider.get_credentials(self._scopes)
            except PlayPulseError:
                raise
            except Exception as exc:  # missing file, bad JSON, no ADC configured...
                raise PlayPulseError(f"Could not load Google credentials ({exc}). {self._setup_hint}") from exc
            self._session = AuthorizedSession(creds)
        return self._session

    def request(self, method: str, url: str, *, params: dict | None = None, json: Any = None, raw: bool = False) -> Any:
        session = self.session
        attempt = 0
        while True:
            try:
                resp = session.request(method, url, params=params, json=json, timeout=self._timeout)
            except requests.RequestException as exc:
                raise PlayPulseError(f"Could not reach Google ({exc.__class__.__name__}: {exc}).") from exc
            if resp.status_code in self.RETRY_STATUSES and attempt < self._max_retries:
                attempt += 1
                retry_after = resp.headers.get("Retry-After", "")
                delay = float(retry_after) if retry_after.isdigit() else self._backoff * (2 ** (attempt - 1))
                time.sleep(min(delay, 30.0))
                continue
            break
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
