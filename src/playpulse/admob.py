"""AdMob API v1: apps, ad units, and network / mediation reports (read-only).

Reports come back as a list of messages: one header, then rows, then a footer. Money is in
micros of the account currency. Quotas are per Cloud project: 900 reporting requests and
120 inventory requests per minute (https://developers.google.com/admob/api/quotas).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from playpulse.google_http import GoogleHttp, PlayPulseError

BASE = "https://admob.googleapis.com/v1"

NETWORK_DIMENSIONS = ("DATE", "MONTH", "WEEK", "AD_UNIT", "APP", "AD_TYPE", "COUNTRY", "FORMAT", "PLATFORM", "MOBILE_OS_VERSION", "GMA_SDK_VERSION", "APP_VERSION_NAME", "SERVING_RESTRICTION")
MEDIATION_DIMENSIONS = ("DATE", "MONTH", "WEEK", "AD_SOURCE", "AD_SOURCE_INSTANCE", "AD_UNIT", "APP", "MEDIATION_GROUP", "COUNTRY", "FORMAT", "PLATFORM", "MOBILE_OS_VERSION", "GMA_SDK_VERSION", "APP_VERSION_NAME", "SERVING_RESTRICTION")
TIME_DIMENSIONS = {"DATE", "MONTH", "WEEK"}

NETWORK_METRICS = ["ESTIMATED_EARNINGS", "IMPRESSIONS", "CLICKS", "AD_REQUESTS", "MATCHED_REQUESTS", "MATCH_RATE", "SHOW_RATE", "IMPRESSION_CTR", "IMPRESSION_RPM"]
MEDIATION_METRICS = ["ESTIMATED_EARNINGS", "IMPRESSIONS", "CLICKS", "AD_REQUESTS", "MATCHED_REQUESTS", "MATCH_RATE", "IMPRESSION_CTR", "OBSERVED_ECPM"]


def parse_date(value: str | None, default: date) -> date:
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise PlayPulseError(f"Dates must look like YYYY-MM-DD, got {value!r}.") from exc


def _date_obj(d: date) -> dict:
    return {"year": d.year, "month": d.month, "day": d.day}


def _metric_value(v: dict) -> float | int | None:
    if "microsValue" in v:
        return round(int(v["microsValue"]) / 1_000_000, 6)
    if "integerValue" in v:
        return int(v["integerValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    return None


def _dim_value(dim: str, v: dict) -> str:
    raw = v.get("value", "")
    if dim == "DATE" or dim == "WEEK":
        if len(raw) == 8:
            return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    if dim == "MONTH" and len(raw) == 6:
        return f"{raw[:4]}-{raw[4:]}"
    return raw


def flatten_report(messages: list[dict]) -> dict:
    """Turn the header/rows/footer stream into {currency, rows, warnings}."""
    if isinstance(messages, dict):  # be lenient if a single object comes back
        messages = [messages]
    header: dict = {}
    footer: dict = {}
    rows: list[dict] = []
    for m in messages:
        if "header" in m:
            header = m["header"]
        elif "footer" in m:
            footer = m["footer"]
        elif "row" in m:
            row = m["row"]
            out: dict[str, Any] = {}
            for dim, v in (row.get("dimensionValues") or {}).items():
                key = dim.lower()
                out[key] = _dim_value(dim, v)
                if v.get("displayLabel"):
                    out[f"{key}_name"] = v["displayLabel"]
            for metric, v in (row.get("metricValues") or {}).items():
                out[metric.lower()] = _metric_value(v)
            rows.append(out)
    currency = (header.get("localizationSettings") or {}).get("currencyCode")
    return {
        "currency": currency,
        "rows": rows,
        "matching_row_count": int(footer["matchingRowCount"]) if footer.get("matchingRowCount") is not None else len(rows),
        "warnings": [w.get("description") or w.get("type") for w in footer.get("warnings", [])],
    }


def add_ecpm(row: dict) -> dict:
    """eCPM = earnings per 1,000 impressions, when the report didn't return it
    (IMPRESSION_RPM in network reports, OBSERVED_ECPM in mediation reports)."""
    imps = row.get("impressions")
    earn = row.get("estimated_earnings")
    if "observed_ecpm" not in row and "impression_rpm" not in row and imps and earn is not None:
        row["ecpm"] = round(earn / imps * 1000, 4)
    return row


def totals(rows: list[dict]) -> dict:
    t: dict[str, Any] = {}
    for k in ("estimated_earnings", "impressions", "clicks", "ad_requests", "matched_requests"):
        vals = [r[k] for r in rows if isinstance(r.get(k), (int, float))]
        if vals:
            t[k] = round(sum(vals), 2) if k == "estimated_earnings" else sum(vals)
    if t.get("impressions"):
        if "estimated_earnings" in t:
            t["ecpm"] = round(t["estimated_earnings"] / t["impressions"] * 1000, 4)
        if "clicks" in t:
            t["ctr_percent"] = round(t["clicks"] / t["impressions"] * 100, 3)
    if t.get("ad_requests") and "matched_requests" in t:
        t["match_rate_percent"] = round(t["matched_requests"] / t["ad_requests"] * 100, 2)
    return t


class AdMobClient:
    def __init__(self, http: GoogleHttp, publisher_id: str | None = None):
        self.http = http
        self._publisher_id = publisher_id

    # ---- account & inventory ----------------------------------------------------------

    def accounts(self) -> list[dict]:
        data = self.http.get(f"{BASE}/accounts")
        return [
            {"publisher_id": a.get("publisherId"), "currency": a.get("currencyCode"), "reporting_time_zone": a.get("reportingTimeZone")}
            for a in data.get("account", [])
        ]

    @property
    def account(self) -> str:
        if not self._publisher_id:
            accounts = self.accounts()
            if not accounts:
                raise PlayPulseError("This Google account has no AdMob account. Sign in with the account that owns your AdMob apps.")
            self._publisher_id = accounts[0]["publisher_id"]
        pid = self._publisher_id
        return f"accounts/{pid if pid.startswith('pub-') else 'pub-' + pid}"

    def _paged(self, path: str, key: str) -> list[dict]:
        items: list[dict] = []
        token = None
        while True:
            params: dict[str, Any] = {"pageSize": 10000}
            if token:
                params["pageToken"] = token
            data = self.http.get(f"{BASE}/{self.account}/{path}", params=params)
            items.extend(data.get(key, []))
            token = data.get("nextPageToken")
            if not token:
                return items

    def apps(self) -> list[dict]:
        out = []
        for a in self._paged("apps", "apps"):
            linked = a.get("linkedAppInfo") or {}
            manual = a.get("manualAppInfo") or {}
            out.append(
                {
                    "app_id": a.get("appId"),
                    "name": linked.get("displayName") or manual.get("displayName"),
                    "platform": a.get("platform"),
                    "package_name": linked.get("appStoreId") if a.get("platform") == "ANDROID" else None,
                    "store_id": linked.get("appStoreId"),
                    "approval_state": a.get("appApprovalState"),
                }
            )
        return out

    def ad_units(self) -> list[dict]:
        return [
            {
                "ad_unit_id": u.get("adUnitId"),
                "app_id": u.get("appId"),
                "name": u.get("displayName"),
                "format": u.get("adFormat"),
                "ad_types": u.get("adTypes", []),
            }
            for u in self._paged("adUnits", "adUnits")
        ]

    def resolve_app_ids(self, apps: list[str] | None) -> list[str] | None:
        """Accept AdMob app ids (ca-app-pub-...~...) or Android package names."""
        if not apps:
            return None
        ids = [a for a in apps if a.startswith("ca-app-pub-")]
        names = [a for a in apps if not a.startswith("ca-app-pub-")]
        if names:
            by_pkg = {x["store_id"]: x["app_id"] for x in self.apps() if x.get("store_id")}
            missing = [n for n in names if n not in by_pkg]
            if missing:
                raise PlayPulseError(
                    f"No AdMob app is linked to {', '.join(missing)}. Use admob_list_apps to see app ids, "
                    "or link the app to its store listing in AdMob."
                )
            ids.extend(by_pkg[n] for n in names)
        return ids

    # ---- reports -----------------------------------------------------------------------

    def report(
        self,
        kind: str,
        start: date,
        end: date,
        dimensions: list[str],
        metrics: list[str] | None = None,
        app_ids: list[str] | None = None,
        countries: list[str] | None = None,
        ad_unit_ids: list[str] | None = None,
        sort_metric: str | None = "ESTIMATED_EARNINGS",
        max_rows: int = 10000,
    ) -> dict:
        allowed = NETWORK_DIMENSIONS if kind == "network" else MEDIATION_DIMENSIONS
        dims = [d.upper() for d in dimensions]
        bad = [d for d in dims if d not in allowed]
        if bad:
            raise PlayPulseError(f"Unknown {kind} report dimension(s) {', '.join(bad)}. Use: {', '.join(allowed).lower()}.")
        if len(TIME_DIMENSIONS.intersection(dims)) > 1:
            raise PlayPulseError("Use at most one of date, week or month.")
        if end < start:
            raise PlayPulseError("end_date is before start_date.")
        metrics = list(metrics or (NETWORK_METRICS if kind == "network" else MEDIATION_METRICS))
        if "AD_TYPE" in dims:  # AdMob rejects these metrics with the AD_TYPE dimension.
            metrics = [m for m in metrics if m not in ("AD_REQUESTS", "MATCH_RATE", "IMPRESSION_RPM")]
        filters = []
        for dim, values in (("APP", app_ids), ("COUNTRY", countries), ("AD_UNIT", ad_unit_ids)):
            if values:
                filters.append({"dimension": dim, "matchesAny": {"values": list(values)}})
        spec: dict[str, Any] = {
            "dateRange": {"startDate": _date_obj(start), "endDate": _date_obj(end)},
            "dimensions": dims,
            "metrics": metrics,
            "maxReportRows": max(1, min(max_rows, 100000)),
        }
        if filters:
            spec["dimensionFilters"] = filters
        sorts = []
        time_dim = next((d for d in dims if d in TIME_DIMENSIONS), None)
        if time_dim:
            sorts.append({"dimension": time_dim, "order": "ASCENDING"})
        if sort_metric:
            sorts.append({"metric": sort_metric, "order": "DESCENDING"})
        if sorts:
            spec["sortConditions"] = sorts
        endpoint = "networkReport:generate" if kind == "network" else "mediationReport:generate"
        data = self.http.post(f"{BASE}/{self.account}/{endpoint}", json={"reportSpec": spec})
        report = flatten_report(data)
        report["rows"] = [add_ecpm(r) for r in report["rows"]]
        report["start_date"] = start.isoformat()
        report["end_date"] = end.isoformat()
        report["totals"] = totals(report["rows"])
        return report


def default_range(days: int = 7, today: date | None = None) -> tuple[date, date]:
    """The last `days` full days, ending yesterday (today's numbers are still moving)."""
    today = today or date.today()
    end = today - timedelta(days=1)
    return end - timedelta(days=days - 1), end
