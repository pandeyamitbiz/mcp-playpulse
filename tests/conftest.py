import pytest
import requests
import responses as responses_lib

from playpulse.google_http import GoogleHttp
from playpulse.publisher import PublisherClient
from playpulse.reporting import ReportingClient
from playpulse.reports import ReportsBucket

PKG = "com.example.app"
BUCKET = "pubsite_prod_rev_0123456789"


class _NoCreds:
    def get_credentials(self, scopes):  # pragma: no cover - session is injected
        raise AssertionError("tests must not load real credentials")


@pytest.fixture
def mocked():
    with responses_lib.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        yield rsps


@pytest.fixture
def http():
    return GoogleHttp(_NoCreds(), session=requests.Session(), backoff=0)


@pytest.fixture
def publisher(http):
    return PublisherClient(http)


@pytest.fixture
def reporting(http):
    return ReportingClient(http)


@pytest.fixture
def bucket(http):
    return ReportsBucket(http, BUCKET)
