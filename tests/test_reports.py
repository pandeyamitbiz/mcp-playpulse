import io
import zipfile

import pytest

from fixtures import PKG, STORAGE
from playpulse.google_http import PlayPulseError
from playpulse.reports import ReportsBucket, decode_csv_bytes, month_range

INSTALLS_CSV = (
    "Date,Package Name,Daily Device Installs,Daily Device Uninstalls,Daily Device Upgrades,"
    "Total User Installs,Daily User Installs,Daily User Uninstalls,Active Device Installs\n"
    f"2026-11-01,{PKG},120,30,400,50000,110,25,21000\n"
    f"2026-11-02,{PKG},80,20,350,50090,75,18,21050\n"
)

COUNTRY_CSV = (
    "Date,Package Name,Country,Daily User Installs,Daily User Uninstalls\n"
    f"2026-11-01,{PKG},IN,100,10\n"
    f"2026-11-01,{PKG},US,5,1\n"
    f"2026-11-02,{PKG},IN,90,12\n"
)

EARNINGS_CSV = (
    "Description,Transaction Date,Transaction Time,Tax Type,Transaction Type,Refund Type,Product Title,Package ID,"
    "Product Type,SKU ID,Hardware,Buyer Country,Buyer State,Buyer Postcode,Buyer Currency,Amount (Buyer Currency),"
    "Currency Conversion Rate,Merchant Currency,Amount (Merchant Currency)\n"
    f"GPA.1,\"Nov 3, 2026\",10:00 AM PST,,Charge,,Pro Upgrade,{PKG},1,pro,phone,IN,,,INR,199.00,1,INR,199.00\n"
    f"GPA.1,\"Nov 3, 2026\",10:00 AM PST,,Google fee,,Pro Upgrade,{PKG},1,pro,phone,IN,,,INR,-29.85,1,INR,-29.85\n"
    f"GPA.2,\"Nov 4, 2026\",11:00 AM PST,,Charge,,Coins,com.other.game,1,coins,phone,US,,,USD,0.99,83,INR,\"1,082.00\"\n"
    f"GPA.2,\"Nov 4, 2026\",11:00 AM PST,,Google fee,,Coins,com.other.game,1,coins,phone,US,,,USD,-0.15,83,INR,-162.30\n"
    f"GPA.3,\"Nov 9, 2026\",9:00 AM PST,,Charge refund,,Pro Upgrade,{PKG},1,pro,phone,IN,,,INR,-199.00,1,INR,-199.00\n"
)


def utf16(text: str) -> bytes:
    return text.encode("utf-16")  # Python adds the BOM, like Play's files


def zipped(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, text)
    return buf.getvalue()


def test_decode_handles_utf16_and_utf8():
    assert decode_csv_bytes(utf16("a,b\n1,2\n")) == "a,b\n1,2\n"
    assert decode_csv_bytes("a,b\n".encode("utf-8-sig")) == "a,b\n"
    assert decode_csv_bytes("a,b\n".encode("utf-16-le")) == "a,b\n"


def test_month_range():
    assert month_range("202611", "202602") == []
    assert month_range("202611", "202702") == ["202611", "202612", "202701", "202702"]
    with pytest.raises(PlayPulseError):
        month_range("2026-11", "202612")


def test_installs_overview_across_months(mocked, bucket):
    mocked.get(f"{STORAGE}/stats%2Finstalls%2Finstalls_{PKG}_202611_overview.csv", body=utf16(INSTALLS_CSV))
    mocked.get(f"{STORAGE}/stats%2Finstalls%2Finstalls_{PKG}_202612_overview.csv", status=404, json={"error": {"message": "No such object"}})

    data = bucket.installs(PKG, ["202611", "202612"])

    assert data["months_missing"] == ["202612"]
    assert len(data["rows"]) == 2
    assert data["rows"][0]["Daily User Installs"] == 110
    s = data["summary"]
    assert s["total_daily_user_installs"] == 185
    assert s["total_daily_device_uninstalls"] == 50
    assert s["latest_total_user_installs"] == 50090
    assert s["latest_active_device_installs"] == 21050
    assert (s["first_date"], s["last_date"]) == ("2026-11-01", "2026-11-02")


def test_installs_by_country(mocked, bucket):
    mocked.get(f"{STORAGE}/stats%2Finstalls%2Finstalls_{PKG}_202611_country.csv", body=utf16(COUNTRY_CSV))
    data = bucket.installs(PKG, ["202611"], "country")
    by = data["summary"]["by_country"]
    assert list(by) == ["IN", "US"]
    assert by["IN"]["total_daily_user_installs"] == 190


def test_installs_rejects_unknown_dimension(bucket):
    with pytest.raises(PlayPulseError):
        bucket.installs(PKG, ["202611"], "planet")


def test_earnings_from_zip(mocked, bucket):
    mocked.get(STORAGE, json={"items": [{"name": "earnings/earnings_202611_1234-1.zip", "size": "100"}]})
    mocked.get(f"{STORAGE}/earnings%2Fearnings_202611_1234-1.zip", body=zipped("PlayApps_202611.csv", EARNINGS_CSV))

    e = bucket.earnings("202611")

    assert e["merchant_currency"] == "INR"
    assert e["net_total"] == round(199 - 29.85 + 1082 - 162.30 - 199, 2)
    assert e["by_transaction_type"]["Charge"] == 1281.0
    top = e["by_app"][0]
    assert top["package_name"] == "com.other.game"
    assert top["net"] == 919.7
    mine = next(a for a in e["by_app"] if a["package_name"] == PKG)
    assert mine["charges"] == 1
    assert mine["Charge refund"] == -199.0

    only = bucket.earnings("202611", package_name=PKG)
    assert [a["package_name"] for a in only["by_app"]] == [PKG]


def test_earnings_not_published_yet(mocked, bucket):
    mocked.get(STORAGE, json={})
    with pytest.raises(PlayPulseError, match="No earnings report for 202612"):
        bucket.earnings("202612")


def test_missing_bucket_explains_setup(http):
    with pytest.raises(PlayPulseError, match="PLAYPULSE_REPORTS_BUCKET"):
        ReportsBucket(http, None).list_files()
