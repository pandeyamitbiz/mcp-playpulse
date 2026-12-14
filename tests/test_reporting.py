import json
from datetime import date

from fixtures import ERROR_ISSUES, PKG, REPORTING, freshness, metric_row
from playpulse.reporting import _interval_params, summarize_by_version


def test_query_uses_latest_available_day(mocked, reporting):
    mocked.get(f"{REPORTING}/apps/{PKG}/crashRateMetricSet", json=freshness("crashRateMetricSet", day=13))
    q = mocked.post(
        f"{REPORTING}/apps/{PKG}/crashRateMetricSet:query",
        json={"rows": [metric_row(12, {"crashRate": 0.02, "distinctUsers": 1000}), metric_row(11, {"crashRate": 0.01, "distinctUsers": 900})]},
    )

    data = reporting.query(PKG, "crash", days=7, dimensions=["versionCode"])

    body = json.loads(q.calls[0].request.body)
    spec = body["timelineSpec"]
    assert spec["aggregationPeriod"] == "DAILY"
    assert (spec["startTime"]["month"], spec["startTime"]["day"]) == (12, 6)
    assert (spec["endTime"]["month"], spec["endTime"]["day"]) == (12, 13)
    assert spec["startTime"]["timeZone"] == {"id": "America/Los_Angeles"}
    assert body["dimensions"] == ["versionCode"]
    assert "userPerceivedCrashRate28dUserWeighted" in body["metrics"]
    # Rows come back sorted by date.
    assert [r["date"] for r in data["rows"]] == ["2026-12-11", "2026-12-12"]
    assert data["rows"][1]["crashRate"] == 0.02


def test_query_paginates(mocked, reporting):
    mocked.get(f"{REPORTING}/apps/{PKG}/anrRateMetricSet", json=freshness("anrRateMetricSet"))
    url = f"{REPORTING}/apps/{PKG}/anrRateMetricSet:query"
    mocked.post(url, json={"rows": [metric_row(10, {"anrRate": 0.001})], "nextPageToken": "p2"})
    mocked.post(url, json={"rows": [metric_row(11, {"anrRate": 0.002})]})
    data = reporting.query(PKG, "anr", days=3)
    assert len(data["rows"]) == 2
    assert json.loads(mocked.calls[2].request.body)["pageToken"] == "p2"


def test_summarize_by_version_is_user_weighted():
    rows = [
        {"date": "2026-12-11", "versionCode": 42, "crashRate": 0.10, "distinctUsers": 100},
        {"date": "2026-12-12", "versionCode": 42, "crashRate": 0.00, "distinctUsers": 300},
        {"date": "2026-12-12", "versionCode": 41, "crashRate": 0.005, "distinctUsers": 5000},
    ]
    out = summarize_by_version(rows, ["crashRate"])
    assert [v["versionCode"] for v in out] == [42, 41]  # newest first
    v42 = out[0]
    assert v42["crashRate_percent"] == 2.5  # (0.10*100 + 0*300) / 400
    assert v42["crashRate_latest_day_percent"] == 0.0
    assert v42["peak_daily_users"] == 300
    assert v42["days"] == 2
    assert out[1]["crashRate_percent"] == 0.5


def test_error_issues(mocked, reporting):
    s = mocked.get(f"{REPORTING}/apps/{PKG}/errorIssues:search", json=ERROR_ISSUES)
    issues = reporting.search_error_issues(PKG, filter="versionCode = 42 AND errorIssueType = CRASH", limit=5)
    params = s.calls[0].request.params
    assert params["filter"] == "versionCode = 42 AND errorIssueType = CRASH"
    assert params["orderBy"] == "distinctUsers desc"
    i = issues[0]
    assert i["issue_id"] == "abc123"
    assert i["distinct_users"] == 640
    assert i["location"].endswith("MainActivity.onCreate")
    assert i["first_version_code"] == 42


def test_interval_params():
    p = _interval_params(7, today=date(2026, 12, 14))
    assert p["interval.startTime.day"] == 7
    assert p["interval.endTime.day"] == 14
    assert p["interval.endTime.timeZone.id"] == "America/Los_Angeles"
