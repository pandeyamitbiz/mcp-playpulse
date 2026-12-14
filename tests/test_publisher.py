import json

import responses

from fixtures import PKG, PUBLISHER, REVIEWS_PAGE_1, REVIEWS_PAGE_2
from playpulse.publisher import summarize_reviews


def test_reviews_paginate_and_simplify(mocked, publisher):
    url = f"{PUBLISHER}/{PKG}/reviews"
    mocked.get(url, json=REVIEWS_PAGE_1, match=[responses.matchers.query_param_matcher({"maxResults": "100"})])
    mocked.get(url, json=REVIEWS_PAGE_2, match=[responses.matchers.query_param_matcher({"maxResults": "99", "token": "next"})])

    reviews = publisher.list_reviews(PKG)

    assert [r["review_id"] for r in reviews] == ["r1", "r2"]
    first = reviews[0]
    assert first["stars"] == 1
    assert first["text"] == "Crashes as soon as I open it"
    assert first["device"] == "Galaxy A52 (a52q)"
    assert first["app_version_code"] == 42
    assert first["last_modified"].startswith("2026-12-13")
    assert first["developer_reply"] is None
    assert reviews[1]["developer_reply"] == "Thanks!"

    summary = summarize_reviews(reviews)
    assert summary["average_stars"] == 3.0
    assert summary["star_distribution"] == {"1": 1, "2": 0, "3": 0, "4": 0, "5": 1}
    assert summary["unanswered"] == 1
    assert summary["by_version"] == {"2.1.0": 1, "2.0.9": 1}


def test_store_listing_uses_throwaway_edit(mocked, publisher):
    base = f"{PUBLISHER}/{PKG}/edits"
    mocked.post(base, json={"id": "e1", "expiryTimeSeconds": "1765700000"})
    mocked.get(f"{base}/e1/details", json={"defaultLanguage": "en-US", "contactEmail": "dev@example.com"})
    mocked.get(
        f"{base}/e1/listings",
        json={"listings": [{"language": "en-US", "title": "Example", "shortDescription": "Short", "fullDescription": "Full"}]},
    )
    delete = mocked.delete(f"{base}/e1", body="")

    listing = publisher.get_store_listing(PKG)

    assert listing["default_language"] == "en-US"
    assert listing["listings"][0]["title"] == "Example"
    assert delete.call_count == 1
    # Never commits anything.
    assert not any(":commit" in c.request.url for c in mocked.calls)


def test_edit_deleted_even_when_read_fails(mocked, publisher):
    base = f"{PUBLISHER}/{PKG}/edits"
    mocked.post(base, json={"id": "e2"})
    mocked.get(f"{base}/e2/details", status=500, json={"error": {"message": "boom"}})
    delete = mocked.delete(f"{base}/e2", body="")
    try:
        publisher.get_store_listing(PKG)
    except Exception as exc:
        assert "500" in str(exc)
    assert delete.call_count == 1


def test_tracks(mocked, publisher):
    base = f"{PUBLISHER}/{PKG}/edits"
    mocked.post(base, json={"id": "e3"})
    mocked.get(
        f"{base}/e3/tracks",
        json={
            "tracks": [
                {
                    "track": "production",
                    "releases": [
                        {"name": "2.1.0", "status": "inProgress", "versionCodes": ["42"], "userFraction": 0.2,
                         "releaseNotes": [{"language": "en-US", "text": "Bug fixes"}]},
                        {"name": "2.0.9", "status": "completed", "versionCodes": ["41"]},
                    ],
                }
            ]
        },
    )
    mocked.delete(f"{base}/e3", body="")
    tracks = publisher.get_tracks(PKG)
    prod = tracks[0]
    assert prod["track"] == "production"
    assert prod["releases"][0]["version_codes"] == [42]
    assert prod["releases"][0]["release_notes"] == {"en-US": "Bug fixes"}
