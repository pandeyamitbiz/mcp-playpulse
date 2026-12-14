"""End-to-end: call the MCP tools through an in-memory MCP client, with Google mocked."""

import json

import anyio
import pytest
from mcp.client import Client

from fixtures import ERROR_ISSUES, ERROR_REPORTS, PKG, PUBLISHER, REPORTING, freshness, metric_row
from playpulse.server import build_server


@pytest.fixture
def server(publisher, reporting, bucket):
    return build_server(publisher, reporting, bucket)


def call(server, name, args=None):
    async def run():
        async with Client(server) as c:
            return await c.call_tool(name, args or {})

    result = anyio.run(run)
    text = result.content[0].text
    return result.is_error, (text if result.is_error else json.loads(text))


def test_lists_all_tools_as_read_only(server):
    async def run():
        async with Client(server) as c:
            return await c.list_tools()

    tools = anyio.run(run).tools
    names = {t.name for t in tools}
    assert {"list_apps", "get_reviews", "get_store_listing", "get_vitals_overview", "get_vitals_by_version",
            "get_top_crashes", "get_crash_report", "get_installs", "get_earnings"} <= names
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


def _mock_vitals(mocked, crash_28d, anr_28d):
    for ms, key, val in (("crashRateMetricSet", "userPerceivedCrashRate", crash_28d), ("anrRateMetricSet", "userPerceivedAnrRate", anr_28d)):
        mocked.get(f"{REPORTING}/apps/{PKG}/{ms}", json=freshness(ms))
        mocked.post(
            f"{REPORTING}/apps/{PKG}/{ms}:query",
            json={"rows": [metric_row(d, {key: val, f"{key}28dUserWeighted": val, "distinctUsers": 1000}) for d in (11, 12)]},
        )


def test_vitals_overview_flags_bad_app(mocked, server):
    mocked.get(f"{REPORTING}/apps:search", json={"apps": [{"name": f"apps/{PKG}", "packageName": PKG, "displayName": "Example"}]})
    _mock_vitals(mocked, crash_28d=0.0213, anr_28d=0.001)

    err, data = call(server, "get_vitals_overview")

    assert not err
    app = data["apps"][0]
    assert app["crash"]["userPerceivedCrashRate_28d_percent"] == 2.13
    assert app["crash"]["status"].startswith("BAD")
    assert app["anr"]["status"] == "ok"
    assert app["crash"]["as_of"] == "2026-12-12"


def test_vitals_by_version(mocked, server):
    for ms in ("crashRateMetricSet", "anrRateMetricSet"):
        mocked.get(f"{REPORTING}/apps/{PKG}/{ms}", json=freshness(ms))
    mocked.post(
        f"{REPORTING}/apps/{PKG}/crashRateMetricSet:query",
        json={"rows": [
            metric_row(12, {"crashRate": 0.08, "userPerceivedCrashRate": 0.07, "distinctUsers": 200}, {"versionCode": 42}),
            metric_row(12, {"crashRate": 0.004, "userPerceivedCrashRate": 0.003, "distinctUsers": 9000}, {"versionCode": 41}),
        ]},
    )
    err, data = call(server, "get_vitals_by_version", {"package_name": PKG, "kind": "crash", "testers_only": True})
    assert not err
    versions = data["crash"]["versions"]
    assert versions[0]["versionCode"] == 42
    assert versions[0]["userPerceivedCrashRate_percent"] == 7.0
    body = json.loads(mocked.calls[-1].request.body)
    assert body["userCohort"] == "APP_TESTERS"
    assert body["dimensions"] == ["versionCode"]


def test_top_crashes_builds_filter(mocked, server):
    s = mocked.get(f"{REPORTING}/apps/{PKG}/errorIssues:search", json=ERROR_ISSUES)
    err, data = call(server, "get_top_crashes", {"package_name": PKG, "version_code": 42, "user_perceived_only": True})
    assert not err
    assert s.calls[0].request.params["filter"] == "versionCode = 42 AND errorIssueType = CRASH AND isUserPerceived"
    assert data["issues"][0]["cause"] == "java.lang.NullPointerException"


def test_crash_report_returns_stack_trace(mocked, server):
    s = mocked.get(f"{REPORTING}/apps/{PKG}/errorReports:search", json=ERROR_REPORTS)
    err, data = call(server, "get_crash_report", {"package_name": PKG, "issue_id": "abc123"})
    assert not err
    assert s.calls[0].request.params["filter"] == "errorIssueId = abc123"
    assert "MainActivity.kt:31" in data["reports"][0]["report_text"]


def test_reviews_filters(mocked, server):
    from fixtures import REVIEWS_PAGE_2, REVIEWS_PAGE_1

    page1 = dict(REVIEWS_PAGE_1, tokenPagination={})
    page1["reviews"] = REVIEWS_PAGE_1["reviews"] + REVIEWS_PAGE_2["reviews"]
    mocked.get(f"{PUBLISHER}/{PKG}/reviews", json=page1)
    err, data = call(server, "get_reviews", {"package_name": PKG, "stars": [1, 2]})
    assert not err
    assert data["summary_last_7_days"]["count"] == 2
    assert [r["review_id"] for r in data["reviews"]] == ["r1"]


def test_permission_error_is_explained(mocked, server):
    mocked.get(f"{REPORTING}/apps:search", status=403, json={"error": {"code": 403, "message": "The caller does not have permission"}})
    err, text = call(server, "list_apps")
    assert err
    assert "403" in text and "Play Console" in text and "Users and permissions" in text
