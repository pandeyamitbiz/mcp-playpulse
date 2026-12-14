"""Play Pulse MCP server: Google Play Console data as tools for Claude."""

from __future__ import annotations

import functools
from datetime import date, timedelta
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from playpulse import __version__
from playpulse.admob import AdMobClient, default_range, parse_date
from playpulse.auth import ADMOB_SCOPES, AuthorizedUserFileProvider, provider_from_settings
from playpulse.config import Settings
from playpulse.google_http import GoogleHttp, PlayPulseError
from playpulse.publisher import PublisherClient, summarize_reviews
from playpulse.reporting import THRESHOLDS, ReportingClient, pct, summarize_by_version
from playpulse.reports import ReportsBucket, month_range

INSTRUCTIONS = """\
Play Pulse reads a developer's Google Play Console data. It never changes anything in Play Console.

- Start with list_apps to get package names.
- Stability: get_vitals_overview for every app at once, then get_vitals_by_version and get_top_crashes
  to find which release is crashing and why, and get_crash_report for a stack trace.
  Play's bad-behavior thresholds are a 1.09% user-perceived crash rate and 0.47% user-perceived ANR
  rate (28-day average); vitals data is usually 1-2 days behind.
- Reviews: get_reviews only sees reviews written or edited in the last 7 days.
- Installs and earnings come from monthly report files that run a few days behind; earnings for a
  month appear early in the following month.
- AdMob (ad revenue): admob_list_apps, then get_admob_earnings for earnings, impressions, eCPM and
  match rate by app, ad unit, country, format or date, and get_admob_mediation_report to compare ad
  sources. AdMob money is in the account currency; recent days are estimates and can still change.
  Prefer one report grouped by several dimensions over many small calls (AdMob has rate limits).
"""

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


def _tool_errors(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except PlayPulseError as exc:
            raise ToolError(str(exc)) from exc

    return wrapper


def _status(value: float | None, threshold: float) -> str:
    if value is None:
        return "no data"
    if value > threshold:
        return "BAD: above Play's threshold"
    if value > threshold * 0.75:
        return "WARNING: close to Play's threshold"
    return "ok"


def build_server(
    publisher: PublisherClient,
    reporting: ReportingClient,
    bucket: ReportsBucket,
    admob: AdMobClient | None = None,
) -> MCPServer:
    mcp = MCPServer("Play Pulse", instructions=INSTRUCTIONS, version=__version__)

    def tool(**kw):
        def deco(fn):
            return mcp.tool(annotations=READ_ONLY, **kw)(_tool_errors(fn))

        return deco

    # ---- apps & listings --------------------------------------------------------------

    @tool()
    def list_apps() -> dict:
        """List every app this Play Console account can see, with package names and titles."""
        apps = reporting.list_apps()
        return {"count": len(apps), "apps": apps}

    @tool()
    def get_store_listing(package_name: str, language: str | None = None) -> dict:
        """Get an app's store listing text (title, short and full description) for every language,
        or one language such as "en-US". Read-only: a temporary edit is opened and discarded."""
        return publisher.get_store_listing(package_name, language)

    @tool()
    def get_releases(package_name: str) -> dict:
        """List the app's release tracks (production, beta, alpha, internal) with each release's status,
        version codes, rollout fraction and release notes. Use it to map version codes to releases."""
        return {"package_name": package_name, "tracks": publisher.get_tracks(package_name)}

    # ---- reviews ----------------------------------------------------------------------

    @tool()
    def get_reviews(
        package_name: str,
        max_results: int = 100,
        stars: list[int] | None = None,
        unanswered_only: bool = False,
        translation_language: str | None = None,
    ) -> dict:
        """Get recent user reviews with a summary (average stars, star distribution, unanswered count,
        reviews per app version). Google's API only returns reviews written or edited in the last 7 days.

        stars: keep only these ratings, e.g. [1, 2] for complaints.
        translation_language: e.g. "en" to translate reviews (the original text is kept too)."""
        reviews = publisher.list_reviews(package_name, max_results=max_results, translation_language=translation_language)
        summary = summarize_reviews(reviews)
        if stars:
            reviews = [r for r in reviews if r.get("stars") in stars]
        if unanswered_only:
            reviews = [r for r in reviews if not r.get("developer_reply")]
        return {"package_name": package_name, "summary_last_7_days": summary, "reviews": reviews}

    # ---- vitals -----------------------------------------------------------------------

    def _overview_for(package_name: str) -> dict:
        result: dict[str, Any] = {"package_name": package_name}
        for kind, key, threshold in (
            ("crash", "userPerceivedCrashRate", THRESHOLDS["user_perceived_crash_rate"]),
            ("anr", "userPerceivedAnrRate", THRESHOLDS["user_perceived_anr_rate"]),
        ):
            data = reporting.query(package_name, kind, days=7)
            rows = data["rows"]
            if not rows:
                result[kind] = {"status": "no data"}
                continue
            latest = rows[-1]
            rolling = latest.get(f"{key}28dUserWeighted")
            result[kind] = {
                "as_of": latest.get("date"),
                f"{key}_28d_percent": pct(rolling),
                "threshold_percent": pct(threshold),
                "status": _status(rolling, threshold),
                f"{key}_daily_percent_last_7_days": {r["date"]: pct(r.get(key)) for r in rows},
                "daily_users_latest": latest.get("distinctUsers"),
            }
        return result

    @tool()
    def get_vitals_overview(package_names: list[str] | None = None) -> dict:
        """Stability health check across apps: 28-day user-perceived crash and ANR rates (the numbers
        Play uses to judge quality), daily rates for the last week, and whether each app is over
        Play's bad-behavior threshold. Leave package_names empty to check every app."""
        packages = package_names or [a["package_name"] for a in reporting.list_apps()]
        apps, errors = [], {}
        for p in packages:
            try:
                apps.append(_overview_for(p))
            except PlayPulseError as exc:
                errors[p] = str(exc)
        apps.sort(key=lambda a: -max((a.get(k, {}).get(m) or 0) / t for k, m, t in (
            ("crash", "userPerceivedCrashRate_28d_percent", 1.09),
            ("anr", "userPerceivedAnrRate_28d_percent", 0.47),
        )))
        out: dict[str, Any] = {"thresholds_percent": {"user_perceived_crash_rate": 1.09, "user_perceived_anr_rate": 0.47}, "apps": apps}
        if errors:
            out["errors"] = errors
        return out

    @tool()
    def get_vitals_by_version(
        package_name: str,
        days: int = 14,
        kind: Literal["crash", "anr", "both"] = "both",
        testers_only: bool = False,
    ) -> dict:
        """Crash and/or ANR rates broken down by app version code, newest version first. Use it to spot
        a bad release: compare the newest version's rate with the one before it.

        Rates are averaged over the period weighted by daily users; *_latest_day_percent is the most
        recent day. testers_only=True shows data from users in your testing tracks only."""
        out: dict[str, Any] = {"package_name": package_name}
        kinds = ["crash", "anr"] if kind == "both" else [kind]
        for k in kinds:
            rate_keys = ["crashRate", "userPerceivedCrashRate"] if k == "crash" else ["anrRate", "userPerceivedAnrRate"]
            data = reporting.query(
                package_name, k, days=days, dimensions=["versionCode"],
                metrics=rate_keys + ["distinctUsers"], user_cohort="APP_TESTERS" if testers_only else None,
            )
            out[k] = {
                "start_date": data["start_date"],
                "end_date_exclusive": data["end_date_exclusive"],
                "versions": summarize_by_version(data["rows"], rate_keys),
            }
        return out

    @tool()
    def get_vitals_by_device(package_name: str, days: int = 28, kind: Literal["crash", "anr"] = "crash", limit: int = 20) -> dict:
        """Crash or ANR rate per device model and per Android API level, worst first. Play flags an app
        when the rate on a single phone model passes 8%."""
        key = "userPerceivedCrashRate" if kind == "crash" else "userPerceivedAnrRate"
        out: dict[str, Any] = {"package_name": package_name, "kind": kind, "per_device_threshold_percent": 8.0}
        for dim in ("deviceModel", "apiLevel"):
            data = reporting.query(package_name, kind, days=days, dimensions=[dim], metrics=[key, "distinctUsers"])
            groups: dict[Any, list[dict]] = {}
            for r in data["rows"]:
                groups.setdefault(r.get(dim), []).append(r)
            summary = []
            for value, rows in groups.items():
                w = sum(r.get("distinctUsers") or 0 for r in rows)
                rate = sum((r.get(key) or 0) * (r.get("distinctUsers") or 0) for r in rows) / w if w else None
                summary.append({dim: value, "label": rows[0].get(f"{dim}Label"), f"{key}_percent": pct(rate), "peak_daily_users": max(r.get("distinctUsers") or 0 for r in rows)})
            summary.sort(key=lambda s: -(s[f"{key}_percent"] or 0))
            out[f"by_{dim}"] = summary[:limit]
        return out

    @tool()
    def get_top_crashes(
        package_name: str,
        version_code: int | None = None,
        kind: Literal["crash", "anr", "all"] = "crash",
        days: int | None = None,
        user_perceived_only: bool = False,
        limit: int = 10,
    ) -> dict:
        """The biggest crash or ANR clusters, ordered by affected users, with the exception type, the
        method where it happened, affected versions and a Play Console link. Filter to one version_code
        to see what broke in a release. Follow up with get_crash_report for a stack trace."""
        parts = []
        if version_code is not None:
            parts.append(f"versionCode = {int(version_code)}")
        if kind == "crash":
            parts.append("errorIssueType = CRASH")
        elif kind == "anr":
            parts.append("errorIssueType = ANR")
        else:
            parts.append("(errorIssueType = CRASH OR errorIssueType = ANR)")
        if user_perceived_only:
            parts.append("isUserPerceived")
        issues = reporting.search_error_issues(package_name, filter=" AND ".join(parts), days=days, limit=limit)
        return {"package_name": package_name, "filter": " AND ".join(parts), "issues": issues}

    @tool()
    def get_crash_report(package_name: str, issue_id: str, limit: int = 2, version_code: int | None = None) -> dict:
        """Sample error reports (full stack traces, device, Android version) for one crash or ANR cluster.
        issue_id comes from get_top_crashes."""
        filt = f"errorIssueId = {issue_id}"
        if version_code is not None:
            filt += f" AND versionCode = {int(version_code)}"
        reports = reporting.search_error_reports(package_name, filter=filt, limit=limit)
        return {"package_name": package_name, "issue_id": issue_id, "reports": reports}

    # ---- installs & earnings (Cloud Storage reports) -----------------------------------

    @tool()
    def get_installs(
        package_name: str,
        start_month: str | None = None,
        end_month: str | None = None,
        dimension: str = "overview",
    ) -> dict:
        """Daily installs, uninstalls, upgrades and active installs from Play's monthly install reports.
        Months are YYYYMM; both default to the current month. dimension can be overview, country,
        app_version, os_version, device, language or carrier. Data runs a few days behind."""
        this_month = date.today().strftime("%Y%m")
        months = month_range(start_month or end_month or this_month, end_month or start_month or this_month)
        return bucket.installs(package_name, months, dimension)

    @tool()
    def get_earnings(month: str | None = None, package_name: str | None = None) -> dict:
        """Earnings for one month (YYYYMM) from Play's earnings report: net total in your payout currency,
        split by app, transaction type (charges, Google fees, taxes, refunds), country and product.
        Defaults to last month, since a month's report appears early in the next month."""
        if not month:
            today = date.today()
            y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
            month = f"{y:04d}{m:02d}"
        return bucket.earnings(month, package_name)

    @tool()
    def list_report_files(prefix: str = "", limit: int = 200) -> dict:
        """List files in the Play reports bucket, e.g. prefix "stats/installs/" or "earnings/".
        Useful for seeing which months and report types are available."""
        files = bucket.list_files(prefix=prefix, limit=limit)
        return {"bucket": bucket.bucket, "count": len(files), "files": files}

    if admob is not None:
        _register_admob_tools(tool, admob)

    return mcp


GROUP_BY_HELP = "date, week, month, app, ad_unit, country, format, platform, app_version_name, mobile_os_version, gma_sdk_version"


def _register_admob_tools(tool, admob: AdMobClient) -> None:
    @tool()
    def admob_list_apps(include_ad_units: bool = False) -> dict:
        """List the AdMob account's apps (AdMob app id, name, platform, linked package name) and,
        optionally, every ad unit with its format."""
        out: dict[str, Any] = {"account": admob.account, "apps": admob.apps()}
        if include_ad_units:
            out["ad_units"] = admob.ad_units()
        return out

    @tool()
    def get_admob_earnings(
        start_date: str | None = None,
        end_date: str | None = None,
        group_by: list[str] | None = None,
        apps: list[str] | None = None,
        countries: list[str] | None = None,
        ad_unit_ids: list[str] | None = None,
        max_rows: int = 500,
    ) -> dict:
        """AdMob network report: estimated earnings, impressions, clicks, eCPM, match rate and show rate.

        start_date / end_date: YYYY-MM-DD; default is the last 7 full days.
        group_by: any of date, week, month, app, ad_unit, country, format, platform,
          app_version_name, mobile_os_version, gma_sdk_version (default ["app"]). Use at most one of
          date / week / month. ad_unit includes app automatically.
        apps: AdMob app ids (ca-app-pub-...~...) or Android package names to filter on.
        countries: two-letter codes such as ["IN", "US"].
        Rows are sorted by date, then by earnings."""
        start_default, end_default = default_range(7)
        start = parse_date(start_date, start_default)
        end = parse_date(end_date, end_default if not start_date else max(start, end_default))
        return admob.report(
            "network", start, end, [g.upper() for g in (group_by or ["app"])],
            app_ids=admob.resolve_app_ids(apps), countries=countries, ad_unit_ids=ad_unit_ids, max_rows=max_rows,
        )

    @tool()
    def get_admob_mediation_report(
        start_date: str | None = None,
        end_date: str | None = None,
        group_by: list[str] | None = None,
        apps: list[str] | None = None,
        countries: list[str] | None = None,
        max_rows: int = 500,
    ) -> dict:
        """AdMob mediation report: earnings, impressions, observed eCPM and match rate per ad source
        (AdMob Network, Meta, AppLovin...), to see which networks pay best.

        group_by: any of ad_source, ad_source_instance, mediation_group, plus the dimensions of
          get_admob_earnings (default ["ad_source"]). Dates default to the last 7 full days."""
        start_default, end_default = default_range(7)
        start = parse_date(start_date, start_default)
        end = parse_date(end_date, end_default if not start_date else max(start, end_default))
        return admob.report(
            "mediation", start, end, [g.upper() for g in (group_by or ["ad_source"])],
            app_ids=admob.resolve_app_ids(apps), countries=countries, max_rows=max_rows,
        )

    @tool()
    def get_admob_overview(days: int = 7) -> dict:
        """Ad revenue trend for every app: earnings, impressions and eCPM for the last `days` full days
        compared with the `days` before that, biggest earners first."""
        cur_start, cur_end = default_range(days)
        prev_end = cur_start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=days - 1)
        cur = admob.report("network", cur_start, cur_end, ["APP"], metrics=["ESTIMATED_EARNINGS", "IMPRESSIONS", "CLICKS"])
        prev = admob.report("network", prev_start, prev_end, ["APP"], metrics=["ESTIMATED_EARNINGS", "IMPRESSIONS", "CLICKS"])
        prev_by_app = {r.get("app"): r for r in prev["rows"]}
        apps = []
        for r in cur["rows"]:
            p = prev_by_app.get(r.get("app"), {})
            now, before = r.get("estimated_earnings") or 0.0, p.get("estimated_earnings") or 0.0
            apps.append({
                "app": r.get("app"),
                "name": r.get("app_name"),
                "earnings": round(now, 2),
                "previous_earnings": round(before, 2),
                "change_percent": round((now - before) / before * 100, 1) if before else None,
                "impressions": r.get("impressions"),
                "ecpm": r.get("ecpm"),
            })
        return {
            "currency": cur["currency"],
            "period": {"start": cur["start_date"], "end": cur["end_date"]},
            "previous_period": {"start": prev["start_date"], "end": prev["end_date"]},
            "total_earnings": cur["totals"].get("estimated_earnings", 0),
            "previous_total_earnings": prev["totals"].get("estimated_earnings", 0),
            "apps": apps,
        }


def build_from_settings(settings: Settings | None = None) -> MCPServer:
    settings = settings or Settings.from_env()
    http = GoogleHttp(provider_from_settings(settings.credentials_file), timeout=settings.timeout)
    admob_http = GoogleHttp(
        AuthorizedUserFileProvider(settings.admob_token_file),
        timeout=settings.timeout,
        scopes=ADMOB_SCOPES,
        setup_hint="Run `uv run playpulse admob-login` once in a terminal (README: 'Connect AdMob'), then restart Claude.",
    )
    return build_server(
        PublisherClient(http),
        ReportingClient(http),
        ReportsBucket(http, settings.reports_bucket),
        AdMobClient(admob_http, settings.admob_publisher_id),
    )


def main(argv: list[str] | None = None) -> None:
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="playpulse", description="Play Pulse MCP server (stdio).")
    sub = parser.add_subparsers(dest="command")
    login = sub.add_parser("admob-login", help="Sign in to AdMob in your browser and save the token.")
    login.add_argument("--client-secrets", help="OAuth client JSON (Desktop app). Default: $PLAYPULSE_ADMOB_CLIENT_SECRETS")
    login.add_argument("--no-browser", action="store_true", help="Print the sign-in URL instead of opening a browser.")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    if args.command == "admob-login":
        from playpulse.auth import admob_login

        secrets = args.client_secrets or settings.admob_client_secrets
        if not secrets:
            parser.error("pass --client-secrets PATH or set PLAYPULSE_ADMOB_CLIENT_SECRETS")
        path = admob_login(secrets, settings.admob_token_file, open_browser=not args.no_browser)
        print(f"AdMob sign-in saved to {path}. Restart Claude to use the AdMob tools.", file=sys.stderr)
        return
    build_from_settings(settings).run("stdio")


if __name__ == "__main__":
    main()
