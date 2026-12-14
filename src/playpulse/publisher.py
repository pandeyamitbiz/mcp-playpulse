"""Android Publisher API v3: reviews, store listings and release tracks."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any

from playpulse.google_http import GoogleHttp, PlayPulseError

BASE = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"


def _ts(value: dict | None) -> str | None:
    if not value or "seconds" not in value:
        return None
    return datetime.fromtimestamp(int(value["seconds"]), tz=timezone.utc).isoformat()


def simplify_review(review: dict) -> dict:
    user: dict = {}
    dev: dict | None = None
    for comment in review.get("comments", []):
        if "userComment" in comment:
            user = comment["userComment"]
        if "developerComment" in comment:
            dev = comment["developerComment"]
    meta = user.get("deviceMetadata", {})
    return {
        "review_id": review.get("reviewId"),
        "author": review.get("authorName"),
        "stars": user.get("starRating"),
        "text": (user.get("text") or "").strip(),
        "original_text": (user.get("originalText") or "").strip() or None,
        "language": user.get("reviewerLanguage"),
        "app_version_code": user.get("appVersionCode"),
        "app_version_name": user.get("appVersionName"),
        "android_os_version": user.get("androidOsVersion"),
        "device": meta.get("productName") or user.get("device"),
        "last_modified": _ts(user.get("lastModified")),
        "thumbs_up": user.get("thumbsUpCount", 0),
        "developer_reply": dev.get("text") if dev else None,
        "developer_reply_time": _ts(dev.get("lastModified")) if dev else None,
    }


class PublisherClient:
    def __init__(self, http: GoogleHttp):
        self.http = http

    def list_reviews(self, package_name: str, max_results: int = 100, translation_language: str | None = None) -> list[dict]:
        """Recent reviews (the API only returns reviews written or edited in the last 7 days)."""
        reviews: list[dict] = []
        token: str | None = None
        while len(reviews) < max_results:
            params: dict[str, Any] = {"maxResults": min(100, max_results - len(reviews))}
            if token:
                params["token"] = token
            if translation_language:
                params["translationLanguage"] = translation_language
            data = self.http.get(f"{BASE}/{package_name}/reviews", params=params)
            reviews.extend(data.get("reviews", []))
            token = (data.get("tokenPagination") or {}).get("nextPageToken")
            if not token:
                break
        return [simplify_review(r) for r in reviews[:max_results]]

    def _with_edit(self, package_name: str, fn):
        """Open a temporary edit, read from it, then delete it. Nothing is ever committed."""
        edit = self.http.post(f"{BASE}/{package_name}/edits", json={})
        edit_id = edit.get("id")
        if not edit_id:
            raise PlayPulseError("Play did not return an edit id.")
        try:
            return fn(f"{BASE}/{package_name}/edits/{edit_id}")
        finally:
            try:
                self.http.delete(f"{BASE}/{package_name}/edits/{edit_id}")
            except PlayPulseError:
                pass  # Unused edits expire on their own.

    def get_store_listing(self, package_name: str, language: str | None = None) -> dict:
        def read(edit_url: str) -> dict:
            details = self.http.get(f"{edit_url}/details")
            if language:
                listings = [self.http.get(f"{edit_url}/listings/{language}")]
            else:
                listings = self.http.get(f"{edit_url}/listings").get("listings", [])
            return {
                "package_name": package_name,
                "default_language": details.get("defaultLanguage"),
                "contact": {
                    "email": details.get("contactEmail"),
                    "website": details.get("contactWebsite"),
                    "phone": details.get("contactPhone"),
                },
                "listings": [
                    {
                        "language": l.get("language"),
                        "title": l.get("title"),
                        "short_description": l.get("shortDescription"),
                        "full_description": l.get("fullDescription"),
                        "video": l.get("video"),
                    }
                    for l in listings
                ],
            }

        return self._with_edit(package_name, read)

    def get_tracks(self, package_name: str) -> list[dict]:
        def read(edit_url: str) -> list[dict]:
            tracks = self.http.get(f"{edit_url}/tracks").get("tracks", [])
            out = []
            for t in tracks:
                out.append(
                    {
                        "track": t.get("track"),
                        "releases": [
                            {
                                "name": r.get("name"),
                                "status": r.get("status"),
                                "version_codes": [int(v) for v in r.get("versionCodes", [])],
                                "user_fraction": r.get("userFraction"),
                                "release_notes": {
                                    n.get("language"): n.get("text") for n in r.get("releaseNotes", [])
                                },
                            }
                            for r in t.get("releases", [])
                        ],
                    }
                )
            return out

        return self._with_edit(package_name, read)


def summarize_reviews(reviews: list[dict]) -> dict:
    stars = [r["stars"] for r in reviews if r.get("stars")]
    dist = Counter(stars)
    return {
        "count": len(reviews),
        "average_stars": round(sum(stars) / len(stars), 2) if stars else None,
        "star_distribution": {str(s): dist.get(s, 0) for s in range(1, 6)},
        "unanswered": sum(1 for r in reviews if not r.get("developer_reply")),
        "by_version": dict(Counter(str(r.get("app_version_name") or r.get("app_version_code") or "unknown") for r in reviews)),
    }
