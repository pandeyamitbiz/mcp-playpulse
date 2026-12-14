"""Play Developer Reporting API v1beta1: Android vitals (crash and ANR rates, error clusters)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from playpulse.google_http import GoogleHttp, PlayPulseError

BASE = "https://playdeveloperreporting.googleapis.com/v1beta1"

# Play's "bad behavior" thresholds (28-day user-weighted average). Above these, Play can lower
# an app's visibility and show a warning on its store listing.
# Source: https://developer.android.com/google/play/vitals
THRESHOLDS = {
    "user_perceived_crash_rate": 0.0109,  # 1.09% overall
    "user_perceived_anr_rate": 0.0047,  # 0.47% overall
    "per_device_model": 0.08,  # 8% on any single phone model
}

CRASH_METRICS = [
    "crashRate",
    "userPerceivedCrashRate",
    "crashRate28dUserWeighted",
    "userPerceivedCrashRate28dUserWeighted",
    "distinctUsers",
]
ANR_METRICS = [
    "anrRate",
    "userPerceivedAnrRate",
    "anrRate28dUserWeighted",
    "userPerceivedAnrRate28dUserWeighted",
    "distinctUsers",
]

METRIC_SETS = {"crash": ("crashRateMetricSet", CRASH_METRICS), "anr": ("anrRateMetricSet", ANR_METRICS)}


def _decimal(metric: dict) -> float | None:
    value = (metric.get("decimalValue") or {}).get("value")
    if value is None or value == "":
        return None
    return float(value)


def _dim(dim: dict) -> Any:
    if "int64Value" in dim:
        return int(dim["int64Value"])
    return dim.get("stringValue")


def _date_of(dt: dict) -> date:
    return date(dt["year"], dt["month"], dt["day"])


def flatten_row(row: dict) -> dict:
    out: dict[str, Any] = {}
    start = row.get("startTime")
    if start:
        out["date"] = _date_of(start).isoformat()
    for d in row.get("dimensions", []):
        out[d["dimension"]] = _dim(d)
        if d.get("valueLabel"):
            out[f"{d['dimension']}Label"] = d["valueLabel"]
    for m in row.get("metrics", []):
        out[m["metric"]] = _decimal(m)
    return out


def pct(value: float | None) -> float | None:
    """API rates are fractions (0.0109 == 1.09%). Return a rounded percentage for display."""
    return None if value is None else round(value * 100, 3)


class ReportingClient:
    def __init__(self, http: GoogleHttp):
        self.http = http

    def list_apps(self) -> list[dict]:
        apps: list[dict] = []
        token = None
        while True:
            params: dict[str, Any] = {"pageSize": 1000}
            if token:
                params["pageToken"] = token
            data = self.http.get(f"{BASE}/apps:search", params=params)
            for a in data.get("apps", []):
                apps.append({"package_name": a.get("packageName"), "display_name": a.get("displayName")})
            token = data.get("nextPageToken")
            if not token:
                return apps

    def latest_daily_end(self, package_name: str, metric_set: str) -> dict:
        """Exclusive end time of the newest DAILY data, e.g. {year, month, day, timeZone}."""
        info = self.http.get(f"{BASE}/apps/{package_name}/{metric_set}")
        for f in (info.get("freshnessInfo") or {}).get("freshnesses", []):
            if f.get("aggregationPeriod") == "DAILY":
                return f["latestEndTime"]
        raise PlayPulseError(f"No daily vitals data is available yet for {package_name}.")

    def query(
        self,
        package_name: str,
        kind: str,
        days: int = 28,
        dimensions: list[str] | None = None,
        filter: str | None = None,
        metrics: list[str] | None = None,
        user_cohort: str | None = None,
    ) -> dict:
        """Query daily crash or ANR rows for the last `days` days of available data."""
        if kind not in METRIC_SETS:
            raise PlayPulseError(f"Unknown vitals kind {kind!r}; use 'crash' or 'anr'.")
        metric_set, default_metrics = METRIC_SETS[kind]
        end = self.latest_daily_end(package_name, metric_set)
        end_date = _date_of(end)
        start_date = end_date - timedelta(days=days)
        tz = end.get("timeZone") or {"id": "America/Los_Angeles"}
        body: dict[str, Any] = {
            "timelineSpec": {
                "aggregationPeriod": "DAILY",
                "startTime": {"year": start_date.year, "month": start_date.month, "day": start_date.day, "timeZone": tz},
                "endTime": {"year": end_date.year, "month": end_date.month, "day": end_date.day, "timeZone": tz},
            },
            "metrics": metrics or default_metrics,
            "dimensions": dimensions or [],
            "pageSize": 10000,
        }
        if filter:
            body["filter"] = filter
        if user_cohort:
            body["userCohort"] = user_cohort
        rows: list[dict] = []
        while True:
            data = self.http.post(f"{BASE}/apps/{package_name}/{metric_set}:query", json=body)
            rows.extend(flatten_row(r) for r in data.get("rows", []))
            token = data.get("nextPageToken")
            if not token:
                break
            body["pageToken"] = token
        rows.sort(key=lambda r: r.get("date", ""))
        return {
            "start_date": start_date.isoformat(),
            "end_date_exclusive": end_date.isoformat(),
            "rows": rows,
        }

    def search_error_issues(
        self,
        package_name: str,
        filter: str | None = None,
        days: int | None = None,
        limit: int = 10,
        order_by: str = "distinctUsers desc",
    ) -> list[dict]:
        params: dict[str, Any] = {"pageSize": min(limit, 1000), "orderBy": order_by, "sampleErrorReportLimit": 1}
        if filter:
            params["filter"] = filter
        if days:
            params.update(_interval_params(days))
        data = self.http.get(f"{BASE}/apps/{package_name}/errorIssues:search", params=params)
        out = []
        for i in data.get("errorIssues", [])[:limit]:
            name = i.get("name", "")
            out.append(
                {
                    "issue_id": name.rsplit("/", 1)[-1],
                    "type": i.get("type"),
                    "cause": i.get("cause"),
                    "location": i.get("location"),
                    "distinct_users": int(i["distinctUsers"]) if i.get("distinctUsers") else None,
                    "share_of_affected_users_percent": _decimal({"decimalValue": i.get("distinctUsersPercent")}),
                    "error_report_count": int(i["errorReportCount"]) if i.get("errorReportCount") else None,
                    "first_version_code": _version(i.get("firstAppVersion")),
                    "last_version_code": _version(i.get("lastAppVersion")),
                    "first_android_api": (i.get("firstOsVersion") or {}).get("apiLevel"),
                    "last_android_api": (i.get("lastOsVersion") or {}).get("apiLevel"),
                    "last_seen": i.get("lastErrorReportTime"),
                    "play_console_link": i.get("issueUri"),
                }
            )
        return out

    def search_error_reports(self, package_name: str, filter: str, limit: int = 3, days: int | None = None) -> list[dict]:
        params: dict[str, Any] = {"pageSize": min(limit, 100), "filter": filter}
        if days:
            params.update(_interval_params(days))
        data = self.http.get(f"{BASE}/apps/{package_name}/errorReports:search", params=params)
        out = []
        for r in data.get("errorReports", [])[:limit]:
            device = r.get("deviceModel") or {}
            out.append(
                {
                    "type": r.get("type"),
                    "event_time": r.get("eventTime"),
                    "version_code": _version(r.get("appVersion")),
                    "android_api": (r.get("osVersion") or {}).get("apiLevel"),
                    "device": device.get("marketingName"),
                    "report_text": r.get("reportText"),
                }
            )
        return out


def _version(v: dict | None) -> int | None:
    if not v or not v.get("versionCode"):
        return None
    return int(v["versionCode"])


def _interval_params(days: int, today: date | None = None) -> dict[str, Any]:
    end = today or date.today()
    start = end - timedelta(days=days)
    params: dict[str, Any] = {}
    for prefix, d in (("interval.startTime", start), ("interval.endTime", end)):
        params[f"{prefix}.year"] = d.year
        params[f"{prefix}.month"] = d.month
        params[f"{prefix}.day"] = d.day
        params[f"{prefix}.timeZone.id"] = "America/Los_Angeles"
    return params


def summarize_by_version(rows: list[dict], rate_keys: list[str]) -> list[dict]:
    """Collapse daily rows (each with a versionCode) into one row per version.

    Rates are averaged weighted by each day's distinctUsers, which is how Play computes
    its own user-weighted averages. `peak_daily_users` is the largest single-day user count
    (Play says not to add distinctUsers across days).
    """
    by_version: dict[Any, dict] = {}
    for r in rows:
        v = r.get("versionCode")
        users = r.get("distinctUsers") or 0
        agg = by_version.setdefault(
            v, {"versionCode": v, "days": 0, "peak_daily_users": 0, "first_date": r.get("date"), "last_date": r.get("date"), "_w": 0.0, "_sums": {}}
        )
        agg["days"] += 1
        agg["peak_daily_users"] = max(agg["peak_daily_users"], users)
        agg["last_date"] = max(agg["last_date"] or "", r.get("date") or "")
        agg["first_date"] = min(agg["first_date"] or "9999", r.get("date") or "9999")
        agg["_w"] += users
        for k in rate_keys:
            if r.get(k) is not None:
                agg["_sums"][k] = agg["_sums"].get(k, 0.0) + r[k] * users
        agg.setdefault("_latest", {})
        if r.get("date") == agg["last_date"]:
            agg["_latest"] = {k: r.get(k) for k in rate_keys}
    out = []
    for agg in by_version.values():
        w = agg.pop("_w")
        sums = agg.pop("_sums")
        latest = agg.pop("_latest")
        for k in rate_keys:
            agg[f"{k}_percent"] = pct(sums[k] / w) if w and k in sums else None
            agg[f"{k}_latest_day_percent"] = pct(latest.get(k))
        out.append(agg)
    out.sort(key=lambda a: (a["versionCode"] is None, -(a["versionCode"] or 0)))
    return out
