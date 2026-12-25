from datetime import datetime, timezone
from typing import Optional

import httpx

from . import RawComplaint

SEARCH_URL = "https://itunes.apple.com/search"
REVIEWS_URL = "https://itunes.apple.com/{country}/rss/customerreviews/page={page}/id={track_id}/sortby=mostrecent/json"
SEVERITY = {1: 3, 2: 2, 3: 1}


def label(entry: dict, *path: str) -> str:
    node = entry
    for key in path:
        node = node.get(key, {}) if isinstance(node, dict) else {}
    return node.get("label", "") if isinstance(node, dict) else ""


def parse_time(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


# Stores to read, in order. Each is read only if the app is listed there under its own name.
COUNTRIES = ("us", "gb", "fr", "ca", "au")  # as stores.IOS_COUNTRIES
PAGES = 10  # Apple's feed stops at 10 pages of 50 reviews


def same_app(app_name: str, listed: str) -> bool:
    """Search returns the closest match even when the app is not in that store, so the listing must carry the name."""
    return app_name.strip().lower() in listed.strip().lower()


def patient_get(client: httpx.Client, url: str, params: Optional[dict] = None) -> Optional[httpx.Response]:
    """Apple's feed is sometimes slow: one retry, then None so the caller keeps what it already read."""
    for _attempt in range(2):
        try:
            return client.get(url, params=params, timeout=20)
        except httpx.TransportError:
            continue
    return None


def fetch_app_store_complaints(
    client: httpx.Client, app_name: str, countries: tuple[str, ...] = COUNTRIES, pages: int = PAGES
) -> list[RawComplaint]:
    """Apple's public customer-reviews feed (iOS only), every page in every store the app is in. Keeps 3 stars or fewer."""
    complaints: dict[tuple[str, str], RawComplaint] = {}
    for country in countries:
        found = patient_get(client, SEARCH_URL, params={"term": app_name, "entity": "software", "limit": 1, "country": country})
        if found is None:
            continue  # this store did not answer; the others still count
        found.raise_for_status()
        results = found.json().get("results", [])
        if not results or not same_app(app_name, str(results[0].get("trackName", ""))):
            continue
        track_id = results[0]["trackId"]
        for page in range(1, pages + 1):
            feed = patient_get(client, REVIEWS_URL.format(country=country, page=page, track_id=track_id))
            if feed is None or feed.status_code >= 400:
                break  # Apple answers past the last page with an error or an empty feed
            entries = feed.json().get("feed", {}).get("entry", [])
            if isinstance(entries, dict):
                entries = [entries]
            reviews = [entry for entry in entries if label(entry, "im:rating")]  # the app's own entry has no rating
            if not reviews:
                break
            for entry in reviews:
                rating = label(entry, "im:rating")
                text = label(entry, "content").strip()
                if not rating.isdigit() or int(rating) > 3 or not text:
                    continue
                link = entry.get("link", {})
                url = link.get("attributes", {}).get("href", "") if isinstance(link, dict) else ""
                author = label(entry, "author", "name")
                complaints.setdefault((author, text), RawComplaint(
                    url=url or f"https://apps.apple.com/{country}/app/id{track_id}",
                    author=author,
                    posted_at=parse_time(label(entry, "updated")),
                    text=text,
                    summary=label(entry, "title").strip() or text[:60],
                    severity=SEVERITY[int(rating)],
                ))
    return list(complaints.values())
