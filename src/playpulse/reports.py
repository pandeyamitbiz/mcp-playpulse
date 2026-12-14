"""Play Console bulk reports in the developer's Cloud Storage bucket (installs, earnings).

These reports have no API of their own. Play writes them as monthly files (daily rows) to a
bucket named like `pubsite_prod_rev_<id>`, usually a few days behind. Layout:

    stats/installs/installs_<package>_<YYYYMM>_<dimension>.csv   (UTF-16)
    earnings/earnings_<YYYYMM>[_<suffix>].zip                     (zip holding a CSV)

Source: https://support.google.com/googleplay/android-developer/answer/6135870
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections import defaultdict
from typing import Any
from urllib.parse import quote

from playpulse.google_http import GoogleHttp, PlayPulseError

STORAGE = "https://storage.googleapis.com/storage/v1/b"

INSTALL_DIMENSIONS = (
    "overview",
    "country",
    "app_version",
    "os_version",
    "device",
    "language",
    "carrier",
)


def decode_csv_bytes(data: bytes) -> str:
    """Play's stats CSVs are UTF-16 with a BOM; earnings CSVs are UTF-8. Handle both."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    if len(data) >= 2 and data[1:2] == b"\x00":
        return data.decode("utf-16-le")
    return data.decode("utf-8-sig")


def parse_csv(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text))
    return [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in reader]


def _num(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value.replace(",", ""))
    except ValueError:
        return None


def _clean(n: float | None) -> float | int | None:
    if n is None:
        return None
    return int(n) if float(n).is_integer() else round(n, 2)


def month_range(start: str, end: str) -> list[str]:
    """Inclusive list of YYYYMM strings."""
    for m in (start, end):
        if len(m) != 6 or not m.isdigit():
            raise PlayPulseError(f"Months must look like YYYYMM, got {m!r}.")
    y, mo = int(start[:4]), int(start[4:])
    out = []
    while f"{y:04d}{mo:02d}" <= end:
        out.append(f"{y:04d}{mo:02d}")
        mo += 1
        if mo == 13:
            y, mo = y + 1, 1
        if len(out) > 60:
            raise PlayPulseError("Ask for at most 60 months at a time.")
    return out


class ReportsBucket:
    def __init__(self, http: GoogleHttp, bucket: str | None):
        self.http = http
        self.bucket = bucket

    def _require_bucket(self) -> str:
        if not self.bucket:
            raise PlayPulseError(
                "No reports bucket is set. In Play Console open Download reports > Statistics, copy the "
                "Cloud Storage URI (gs://pubsite_prod_rev_...), and set PLAYPULSE_REPORTS_BUCKET to it."
            )
        return self.bucket

    def list_files(self, prefix: str = "", limit: int = 1000) -> list[dict]:
        bucket = self._require_bucket()
        items: list[dict] = []
        token = None
        while len(items) < limit:
            params: dict[str, Any] = {"prefix": prefix, "maxResults": min(1000, limit - len(items)), "fields": "items(name,size,updated),nextPageToken"}
            if token:
                params["pageToken"] = token
            data = self.http.get(f"{STORAGE}/{bucket}/o", params=params)
            items.extend({"name": i["name"], "size": int(i.get("size", 0)), "updated": i.get("updated")} for i in data.get("items", []))
            token = data.get("nextPageToken")
            if not token:
                break
        return items

    def download(self, name: str) -> bytes:
        bucket = self._require_bucket()
        return self.http.download(f"{STORAGE}/{bucket}/o/{quote(name, safe='')}", params={"alt": "media"})

    def read_csv(self, name: str) -> list[dict[str, str]]:
        data = self.download(name)
        if name.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                rows: list[dict[str, str]] = []
                for member in zf.namelist():
                    if member.lower().endswith(".csv"):
                        rows.extend(parse_csv(decode_csv_bytes(zf.read(member))))
                return rows
        return parse_csv(decode_csv_bytes(data))

    # --- installs -------------------------------------------------------------------------

    def installs(self, package_name: str, months: list[str], dimension: str = "overview") -> dict:
        if dimension not in INSTALL_DIMENSIONS:
            raise PlayPulseError(f"dimension must be one of {', '.join(INSTALL_DIMENSIONS)}.")
        rows: list[dict] = []
        missing: list[str] = []
        for month in months:
            name = f"stats/installs/installs_{package_name}_{month}_{dimension}.csv"
            try:
                raw = self.read_csv(name)
            except PlayPulseError as exc:
                if "404" in str(exc):
                    missing.append(month)
                    continue
                raise
            for r in raw:
                row: dict[str, Any] = {}
                for k, v in r.items():
                    if k == "Package Name":
                        continue
                    n = _num(v)
                    row[k] = _clean(n) if n is not None and k != "Date" else v
                rows.append(row)
        return {"package_name": package_name, "dimension": dimension, "rows": rows, "months_missing": missing, "summary": summarize_installs(rows, dimension)}

    # --- earnings -------------------------------------------------------------------------

    def earnings_files(self, month: str) -> list[str]:
        return [f["name"] for f in self.list_files(prefix=f"earnings/earnings_{month}") if f["name"].endswith(".zip")]

    def earnings(self, month: str, package_name: str | None = None) -> dict:
        files = self.earnings_files(month)
        if not files:
            raise PlayPulseError(
                f"No earnings report for {month} yet. Play publishes each month's earnings file early the next month (usually by the 5th)."
            )
        rows: list[dict[str, str]] = []
        for f in files:
            rows.extend(self.read_csv(f))
        return summarize_earnings(rows, month, package_name)


SUM_INSTALL_COLUMNS = ("Daily Device Installs", "Daily Device Uninstalls", "Daily Device Upgrades", "Daily User Installs", "Daily User Uninstalls", "Install events", "Update events", "Uninstall events")
LATEST_INSTALL_COLUMNS = ("Current Device Installs", "Installs on active devices", "Active Device Installs", "Current User Installs", "Total User Installs")


def summarize_installs(rows: list[dict], dimension: str) -> dict:
    """Totals of the daily columns, plus the most recent value of the running-total columns."""
    if not rows:
        return {}
    group_key = None
    if dimension != "overview":
        known = {"Date", *SUM_INSTALL_COLUMNS, *LATEST_INSTALL_COLUMNS}
        group_key = next((k for k in rows[0] if k not in known), None)
    summary: dict[str, Any] = {"first_date": min(r.get("Date", "") for r in rows), "last_date": max(r.get("Date", "") for r in rows)}

    def totals(subset: list[dict]) -> dict:
        t: dict[str, Any] = {}
        for c in SUM_INSTALL_COLUMNS:
            vals = [r[c] for r in subset if isinstance(r.get(c), (int, float))]
            if vals:
                t[f"total_{c.lower().replace(' ', '_')}"] = _clean(sum(vals))
        last_date = max(r.get("Date", "") for r in subset)
        latest = [r for r in subset if r.get("Date") == last_date]
        for c in LATEST_INSTALL_COLUMNS:
            vals = [r[c] for r in latest if isinstance(r.get(c), (int, float))]
            if vals:
                t[f"latest_{c.lower().replace(' ', '_')}"] = _clean(sum(vals))
        return t

    if group_key:
        groups: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            groups[str(r.get(group_key))].append(r)
        per = {g: totals(rs) for g, rs in groups.items()}
        sort_col = next((k for k in ("total_daily_user_installs", "total_daily_device_installs") if any(k in v for v in per.values())), None)
        ordered = sorted(per.items(), key=lambda kv: -(kv[1].get(sort_col, 0) if sort_col else 0))
        summary["by_" + group_key.lower().replace(" ", "_")] = dict(ordered[:25])
    else:
        summary.update(totals(rows))
    return summary


def _col(row: dict, *names: str) -> str:
    for n in names:
        if n in row:
            return row[n]
    return ""


def summarize_earnings(rows: list[dict[str, str]], month: str, package_name: str | None = None) -> dict:
    """Net earnings in merchant currency, by app and by transaction type (charges, Google fees, taxes, refunds)."""
    pkg_cols = ("Package ID", "Product id", "Product ID", "Package Name")
    if package_name:
        rows = [r for r in rows if _col(r, *pkg_cols) == package_name]
    currency = sorted({_col(r, "Merchant Currency") for r in rows if _col(r, "Merchant Currency")})
    by_app: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    by_type: dict[str, float] = defaultdict(float)
    by_country: dict[str, float] = defaultdict(float)
    by_product: dict[str, float] = defaultdict(float)
    titles: dict[str, str] = {}
    charges: dict[str, int] = defaultdict(int)
    total = 0.0
    for r in rows:
        amount = _num(_col(r, "Amount (Merchant Currency)")) or 0.0
        pkg = _col(r, *pkg_cols) or "unknown"
        ttype = _col(r, "Transaction Type") or "unknown"
        total += amount
        by_type[ttype] += amount
        by_app[pkg][ttype] += amount
        by_app[pkg]["net"] += amount
        if ttype == "Charge":
            charges[pkg] += 1
        country = _col(r, "Buyer Country")
        if country:
            by_country[country] += amount
        sku = _col(r, "SKU ID", "Sku Id")
        if sku:
            by_product[f"{pkg}:{sku}"] += amount
        title = _col(r, "Product Title")
        if title and pkg not in titles:
            titles[pkg] = title

    def rounded(d: dict[str, float]) -> dict[str, float]:
        return {k: round(v, 2) for k, v in sorted(d.items(), key=lambda kv: -kv[1])}

    apps = []
    for pkg, vals in sorted(by_app.items(), key=lambda kv: -kv[1]["net"]):
        apps.append({"package_name": pkg, "product_title": titles.get(pkg), "charges": charges.get(pkg, 0), **rounded(vals)})
    return {
        "month": month,
        "merchant_currency": currency[0] if len(currency) == 1 else currency,
        "net_total": round(total, 2),
        "transactions": len(rows),
        "by_transaction_type": rounded(by_type),
        "by_app": apps,
        "top_countries": dict(list(rounded(by_country).items())[:15]),
        "top_products": dict(list(rounded(by_product).items())[:15]),
    }
