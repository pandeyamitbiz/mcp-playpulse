import json
from datetime import date

import anyio
import pytest
import requests
from mcp.client import Client

from playpulse.admob import AdMobClient, default_range, flatten_report
from playpulse.auth import AuthorizedUserFileProvider
from playpulse.google_http import GoogleHttp, PlayPulseError
from playpulse.server import build_server

ADMOB = "https://admob.googleapis.com/v1"
ACCOUNT = "accounts/pub-1111222233334444"
APP_A = "ca-app-pub-1111222233334444~1000000001"
APP_B = "ca-app-pub-1111222233334444~1000000002"


def report(rows, currency="INR"):
    """A networkReport:generate response: header, rows, footer."""
    return (
        [{"header": {"dateRange": {}, "localizationSettings": {"currencyCode": currency, "languageCode": "en-US"}}}]
        + [{"row": r} for r in rows]
        + [{"footer": {"matchingRowCount": str(len(rows))}}]
    )


def row(app, name, micros, imps, clicks=0, date_=None, country=None):
    dims = {"APP": {"value": app, "displayLabel": name}}
    if date_:
        dims["DATE"] = {"value": date_}
    if country:
        dims["COUNTRY"] = {"value": country}
    return {
        "dimensionValues": dims,
        "metricValues": {
            "ESTIMATED_EARNINGS": {"microsValue": str(micros)},
            "IMPRESSIONS": {"integerValue": str(imps)},
            "CLICKS": {"integerValue": str(clicks)},
            "MATCH_RATE": {"doubleValue": 0.92},
        },
    }


APPS = {
    "apps": [
        {"name": f"{ACCOUNT}/apps/1", "appId": APP_A, "platform": "ANDROID", "appApprovalState": "APPROVED",
         "linkedAppInfo": {"appStoreId": "com.example.app", "displayName": "Example"}},
        {"name": f"{ACCOUNT}/apps/2", "appId": APP_B, "platform": "ANDROID", "manualAppInfo": {"displayName": "Unlinked"}},
    ]
}


@pytest.fixture
def admob_http():
    return GoogleHttp(None, session=requests.Session(), backoff=0)


@pytest.fixture
def admob(admob_http):
    return AdMobClient(admob_http, "pub-1111222233334444")


def test_flatten_report_converts_micros_and_dates():
    data = flatten_report(report([row(APP_A, "Example", 12_345_678, 5000, 40, date_="20261212")]))
    assert data["currency"] == "INR"
    r = data["rows"][0]
    assert r["estimated_earnings"] == 12.345678
    assert r["impressions"] == 5000
    assert r["date"] == "2026-12-12"
    assert r["app"] == APP_A and r["app_name"] == "Example"
    assert r["match_rate"] == 0.92
    assert data["matching_row_count"] == 1


def test_report_request_and_totals(mocked, admob):
    call = mocked.post(f"{ADMOB}/{ACCOUNT}/networkReport:generate",
                       json=report([row(APP_A, "Example", 3_000_000, 1000, 10, country="IN"),
                                    row(APP_A, "Example", 1_000_000, 1000, 30, country="US")]))
    out = admob.report("network", date(2026, 12, 1), date(2026, 12, 7), ["DATE", "COUNTRY"], app_ids=[APP_A], countries=["IN", "US"])

    spec = json.loads(call.calls[0].request.body)["reportSpec"]
    assert spec["dateRange"] == {"startDate": {"year": 2026, "month": 12, "day": 1}, "endDate": {"year": 2026, "month": 12, "day": 7}}
    assert spec["dimensions"] == ["DATE", "COUNTRY"]
    assert {"dimension": "APP", "matchesAny": {"values": [APP_A]}} in spec["dimensionFilters"]
    assert spec["sortConditions"][0] == {"dimension": "DATE", "order": "ASCENDING"}
    assert spec["sortConditions"][1] == {"metric": "ESTIMATED_EARNINGS", "order": "DESCENDING"}
    assert out["rows"][0]["ecpm"] == 3.0
    assert out["totals"] == {"estimated_earnings": 4.0, "impressions": 2000, "clicks": 40, "ecpm": 2.0, "ctr_percent": 2.0}


def test_ad_type_drops_incompatible_metrics(mocked, admob):
    call = mocked.post(f"{ADMOB}/{ACCOUNT}/networkReport:generate", json=report([]))
    admob.report("network", date(2026, 12, 1), date(2026, 12, 1), ["AD_TYPE"])
    metrics = json.loads(call.calls[0].request.body)["reportSpec"]["metrics"]
    assert not {"AD_REQUESTS", "MATCH_RATE", "IMPRESSION_RPM"} & set(metrics)


@pytest.mark.parametrize("dims,msg", [(["DATE", "MONTH"], "at most one"), (["PLANET"], "Unknown network"), (["AD_SOURCE"], "Unknown network")])
def test_bad_dimensions_rejected_before_calling_google(admob, dims, msg):
    with pytest.raises(PlayPulseError, match=msg):
        admob.report("network", date(2026, 12, 1), date(2026, 12, 2), dims)


def test_package_names_resolve_to_app_ids(mocked, admob):
    mocked.get(f"{ADMOB}/{ACCOUNT}/apps", json=APPS)
    assert admob.resolve_app_ids(["com.example.app", APP_B]) == [APP_B, APP_A]
    with pytest.raises(PlayPulseError, match="No AdMob app is linked to com.nope"):
        admob.resolve_app_ids(["com.nope"])


def test_publisher_id_found_from_accounts(mocked, admob_http):
    mocked.get(f"{ADMOB}/accounts", json={"account": [{"name": ACCOUNT, "publisherId": "pub-1111222233334444", "currencyCode": "INR", "reportingTimeZone": "Asia/Kolkata"}]})
    assert AdMobClient(admob_http).account == ACCOUNT


def test_rate_limit_is_retried(mocked, admob):
    url = f"{ADMOB}/{ACCOUNT}/apps"
    mocked.get(url, status=429, json={"error": {"message": "Quota exceeded"}})
    mocked.get(url, json=APPS)
    assert len(admob.apps()) == 2


def test_rate_limit_gives_up_with_hint(mocked, admob):
    mocked.get(f"{ADMOB}/{ACCOUNT}/apps", status=429, json={"error": {"message": "Quota exceeded"}})
    with pytest.raises(PlayPulseError, match="rate limit"):
        admob.apps()


def test_default_range_is_last_full_days():
    assert default_range(7, today=date(2026, 12, 14)) == (date(2026, 12, 7), date(2026, 12, 13))


def _call(server, name, args=None):
    async def run():
        async with Client(server) as c:
            return await c.call_tool(name, args or {})

    result = anyio.run(run)
    text = result.content[0].text
    return result.is_error, (text if result.is_error else json.loads(text))


@pytest.fixture
def server(publisher, reporting, bucket, admob):
    return build_server(publisher, reporting, bucket, admob)


def test_admob_tools_are_read_only(server):
    async def run():
        async with Client(server) as c:
            return await c.list_tools()

    tools = {t.name: t for t in anyio.run(run).tools}
    for name in ("admob_list_apps", "get_admob_earnings", "get_admob_mediation_report", "get_admob_overview"):
        assert tools[name].annotations.read_only_hint


def test_overview_compares_periods(mocked, server):
    url = f"{ADMOB}/{ACCOUNT}/networkReport:generate"
    mocked.post(url, json=report([row(APP_A, "Example", 30_000_000, 10000), row(APP_B, "Unlinked", 2_000_000, 900)]))
    mocked.post(url, json=report([row(APP_A, "Example", 20_000_000, 9000)]))
    err, data = _call(server, "get_admob_overview", {"days": 7})
    assert not err
    assert data["total_earnings"] == 32.0 and data["previous_total_earnings"] == 20.0
    a = data["apps"][0]
    assert a["name"] == "Example" and a["change_percent"] == 50.0 and a["ecpm"] == 3.0
    assert data["apps"][1]["change_percent"] is None


def test_earnings_tool_filters_by_package(mocked, server):
    mocked.get(f"{ADMOB}/{ACCOUNT}/apps", json=APPS)
    call = mocked.post(f"{ADMOB}/{ACCOUNT}/networkReport:generate", json=report([row(APP_A, "Example", 1_500_000, 500)]))
    err, data = _call(server, "get_admob_earnings", {"start_date": "2026-12-01", "end_date": "2026-12-07", "group_by": ["date", "app"], "apps": ["com.example.app"]})
    assert not err
    spec = json.loads(call.calls[0].request.body)["reportSpec"]
    assert spec["dimensionFilters"] == [{"dimension": "APP", "matchesAny": {"values": [APP_A]}}]
    assert data["totals"]["estimated_earnings"] == 1.5


def test_mediation_tool(mocked, server):
    call = mocked.post(f"{ADMOB}/{ACCOUNT}/mediationReport:generate", json=report([{
        "dimensionValues": {"AD_SOURCE": {"value": "5450213213286189855", "displayLabel": "AdMob Network"}},
        "metricValues": {"ESTIMATED_EARNINGS": {"microsValue": "4000000"}, "IMPRESSIONS": {"integerValue": "2000"},
                         "OBSERVED_ECPM": {"microsValue": "2000000"}},
    }]))
    err, data = _call(server, "get_admob_mediation_report", {"start_date": "2026-12-01", "end_date": "2026-12-07"})
    assert not err
    assert json.loads(call.calls[0].request.body)["reportSpec"]["dimensions"] == ["AD_SOURCE"]
    r = data["rows"][0]
    assert r["ad_source_name"] == "AdMob Network" and r["observed_ecpm"] == 2.0 and "ecpm" not in r


def test_missing_login_explains_next_step(tmp_path, publisher, reporting, bucket):
    http = GoogleHttp(AuthorizedUserFileProvider(str(tmp_path / "none.json")), setup_hint="Run `uv run playpulse admob-login`")
    server = build_server(publisher, reporting, bucket, AdMobClient(http, "pub-1"))
    err, text = _call(server, "admob_list_apps")
    assert err and "admob-login" in text
