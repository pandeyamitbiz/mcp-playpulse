"""Canned Google API responses, shaped like the real ones."""

PKG = "com.example.app"
REPORTING = "https://playdeveloperreporting.googleapis.com/v1beta1"
PUBLISHER = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"
STORAGE = "https://storage.googleapis.com/storage/v1/b/pubsite_prod_rev_0123456789/o"

LA = {"id": "America/Los_Angeles"}


def freshness(metric_set: str, year=2026, month=12, day=13):
    return {
        "name": f"apps/{PKG}/{metric_set}",
        "freshnessInfo": {
            "freshnesses": [
                {"aggregationPeriod": "HOURLY", "latestEndTime": {"year": year, "month": month, "day": day, "hours": 5, "timeZone": {"id": "UTC"}}},
                {"aggregationPeriod": "DAILY", "latestEndTime": {"year": year, "month": month, "day": day, "timeZone": LA}},
            ]
        },
    }


def metric_row(day, metrics: dict, dims: dict | None = None, month=12, year=2026):
    return {
        "aggregationPeriod": "DAILY",
        "startTime": {"year": year, "month": month, "day": day, "timeZone": LA},
        "dimensions": [
            {"dimension": k, "int64Value": str(v)} if isinstance(v, int) else {"dimension": k, "stringValue": v, "valueLabel": f"{v} label"}
            for k, v in (dims or {}).items()
        ],
        "metrics": [{"metric": k, "decimalValue": {"value": str(v)}} for k, v in metrics.items()],
    }


REVIEWS_PAGE_1 = {
    "reviews": [
        {
            "reviewId": "r1",
            "authorName": "Asha",
            "comments": [
                {
                    "userComment": {
                        "text": "\tCrashes as soon as I open it",
                        "lastModified": {"seconds": "1797152400"},
                        "starRating": 1,
                        "reviewerLanguage": "en",
                        "device": "a52",
                        "androidOsVersion": 34,
                        "appVersionCode": 42,
                        "appVersionName": "2.1.0",
                        "thumbsUpCount": 3,
                        "deviceMetadata": {"productName": "Galaxy A52 (a52q)"},
                    }
                }
            ],
        }
    ],
    "tokenPagination": {"nextPageToken": "next"},
}

REVIEWS_PAGE_2 = {
    "reviews": [
        {
            "reviewId": "r2",
            "authorName": "Ben",
            "comments": [
                {"userComment": {"text": "Love it", "lastModified": {"seconds": "1797066000"}, "starRating": 5, "appVersionCode": 41, "appVersionName": "2.0.9"}},
                {"developerComment": {"text": "Thanks!", "lastModified": {"seconds": "1797069600"}}},
            ],
        }
    ]
}

ERROR_ISSUES = {
    "errorIssues": [
        {
            "name": f"apps/{PKG}/errorIssues/abc123",
            "type": "CRASH",
            "cause": "java.lang.NullPointerException",
            "location": "com.example.app.MainActivity.onCreate",
            "errorReportCount": "812",
            "distinctUsers": "640",
            "distinctUsersPercent": {"value": "71.5"},
            "firstAppVersion": {"versionCode": "42"},
            "lastAppVersion": {"versionCode": "42"},
            "firstOsVersion": {"apiLevel": "29"},
            "lastOsVersion": {"apiLevel": "35"},
            "lastErrorReportTime": "2026-12-13T10:00:00Z",
            "issueUri": "https://play.google.com/console/developers/1/app/2/vitals/crashes/abc123/details",
        }
    ]
}

ERROR_REPORTS = {
    "errorReports": [
        {
            "name": f"apps/{PKG}/errorReports/r9",
            "type": "CRASH",
            "issue": f"apps/{PKG}/errorIssues/abc123",
            "reportText": "FATAL EXCEPTION: main\njava.lang.NullPointerException\n\tat com.example.app.MainActivity.onCreate(MainActivity.kt:31)",
            "eventTime": "2026-12-13T10:00:00Z",
            "appVersion": {"versionCode": "42"},
            "osVersion": {"apiLevel": "34"},
            "deviceModel": {"marketingName": "Samsung Galaxy A52"},
        }
    ]
}
