"""App Store and Google Play reviews, after github.com/AmineMerad/competitor-reviews.

- Each competitor has pinned store IDs: searching a store by name can find the wrong app (Google Play's "Sarwa" is a
  real-estate app). Known competitors come pinned; others are looked up once and saved, and can be corrected in Settings.
- iOS: Apple's public customer-reviews feed, up to 10 pages of 50 per country.
- Android: google-play-scraper, which reads Google Play's public pages. It is unofficial and can break when Google
  changes them; a failure only fails that step of the run.
- Every review is stored with its rating, and updated when its author edits it. Reviews of 3 stars or fewer come back
  as complaints for the radar to group.
"""

import io
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional

import httpx
from sqlmodel import Session, select

from . import csv_safe
from .agents import RawComplaint
from .agents.appstore import REVIEWS_URL, SEARCH_URL, SEVERITY, label, parse_time, patient_get, same_app
from .models import StoreReview, TrackedApp

STORES = ("app_store", "google_play")
IOS_COUNTRIES = ("us", "gb", "ae", "sa", "my", "ca", "au")
ANDROID_COUNTRIES = ("us", "ae")  # Google Play returns mostly the same English reviews whatever the country
IOS_PAGES = 10  # Apple's feed stops at 10 pages (about 500 reviews)
ANDROID_MAX = 500  # per country
ANDROID_PAGE = 200
COMPLAINT_STARS = 3
RATING_DAYS = 30  # the window for rating stats, as in the reference project

# name_key: (App Store ID, Google Play package), from the reference project's config.
KNOWN_STORE_IDS: dict[str, tuple[str, str]] = {
    "wahed": ("1440724971", "com.wahed.mobile"),
    "betterment": ("393156562", "com.betterment"),
    "moomoo": ("1440255819", "com.moomoo.trade"),
    "sarwa": ("1554353496", "co.sarwa"),
}


@dataclass
class Review:
    store: str
    review_id: str
    country: str
    rating: int
    title: str
    text: str
    author: str
    app_version: str
    review_date: datetime
    thumbs_up: int
    developer_reply: str


def parse_ios(entries: Any, country: str) -> list[Review]:
    """Apple's feed entries. A feed with one entry gives a dict, not a list; the app's own entry has no rating."""
    if isinstance(entries, dict):
        entries = [entries]
    found = []
    for entry in entries or []:
        rating = label(entry, "im:rating")
        if not rating.isdigit():
            continue
        votes = label(entry, "im:voteSum")
        found.append(Review(
            store="app_store", review_id=label(entry, "id"), country=country, rating=int(rating),
            title=label(entry, "title").strip(), text=label(entry, "content").strip(), author=label(entry, "author", "name"),
            app_version=label(entry, "im:version"), review_date=parse_time(label(entry, "updated")),
            thumbs_up=int(votes) if votes.lstrip("-").isdigit() else 0, developer_reply="",  # the feed has no replies
        ))
    return found


def ios_link(entry_link: Any, country: str, ios_id: str) -> str:
    url = entry_link.get("attributes", {}).get("href", "") if isinstance(entry_link, dict) else ""
    return url or f"https://apps.apple.com/{country}/app/id{ios_id}"


def play_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def parse_play(items: Iterable[dict], country: str) -> list[Review]:
    return [
        Review(
            store="google_play", review_id=str(item["reviewId"]), country=country, rating=int(item.get("score") or 0), title="",
            text=str(item.get("content") or "").strip(), author=str(item.get("userName") or ""),
            app_version=str(item.get("reviewCreatedVersion") or item.get("appVersion") or ""), review_date=play_time(item.get("at")),
            thumbs_up=int(item.get("thumbsUpCount") or 0), developer_reply=str(item.get("replyContent") or ""),
        )
        for item in items
        if item.get("reviewId")
    ]


def find_ios_id(client: httpx.Client, name: str, countries: tuple[str, ...]) -> str:
    for country in countries:
        found = patient_get(client, SEARCH_URL, params={"term": name, "entity": "software", "limit": 1, "country": country})
        if found is None or found.status_code >= 400:
            continue
        results = found.json().get("results", [])
        if results and same_app(name, str(results[0].get("trackName", ""))):
            return str(results[0]["trackId"])
    return ""


def find_android_package(name: str, search: Callable[..., list[dict]]) -> str:
    """The first hit whose title starts with the app's name. Can still pick a namesake; Settings shows it to check."""
    wanted = name.strip().lower()
    for hit in search(name, lang="en", country="us", n_hits=5):
        title = str(hit.get("title") or "").strip().lower()
        if title == wanted or (title.startswith(wanted) and not title[len(wanted)].isalnum()):
            return str(hit.get("appId") or "")
    return ""


class GooglePlay:
    """google-play-scraper, imported only when used."""

    def reviews(self, package: str, lang: str, country: str, sort: Any, count: int, continuation_token: Any = None):
        from google_play_scraper import reviews

        return reviews(package, lang=lang, country=country, sort=sort, count=count, continuation_token=continuation_token)

    def search(self, query: str, lang: str = "en", country: str = "us", n_hits: int = 5) -> list[dict]:
        from google_play_scraper import search

        return search(query, lang=lang, country=country, n_hits=n_hits)


def newest_sort() -> Any:
    try:
        from google_play_scraper import Sort

        return Sort.NEWEST
    except ImportError:  # tests stand in for the library
        return "newest"


class StoreReader:
    def __init__(
        self, http: httpx.Client, play: Any = None, sleep: Callable[[float], None] = time.sleep,
        ios_countries: tuple[str, ...] = IOS_COUNTRIES, android_countries: tuple[str, ...] = ANDROID_COUNTRIES,
    ):
        self.http, self.play, self.sleep = http, play or GooglePlay(), sleep
        self.ios_countries, self.android_countries = ios_countries, android_countries

    def store_id(self, session: Session, app: TrackedApp, store: str) -> str:
        """The pinned ID, else the known one, else a lookup by name; saved on the app either way."""
        current = app.ios_id if store == "app_store" else app.android_package
        if current:
            return current
        known = KNOWN_STORE_IDS.get(app.name_key, ("", ""))
        if store == "app_store":
            found = known[0] or find_ios_id(self.http, app.name, self.ios_countries)
            app.ios_id = found
        else:
            found = known[1] or find_android_package(app.name, self.play.search)
            app.android_package = found
        if found:
            session.add(app)
            session.commit()
            session.refresh(app)
        return found

    def ios(self, ios_id: str) -> list[tuple[Review, str]]:
        found: list[tuple[Review, str]] = []
        for country in self.ios_countries:
            for page in range(1, IOS_PAGES + 1):
                feed = patient_get(self.http, REVIEWS_URL.format(country=country, page=page, track_id=ios_id))
                if feed is None or feed.status_code >= 400:
                    break  # Apple answers past the last page with an error or an empty feed
                entries = feed.json().get("feed", {}).get("entry", [])
                listed = [entries] if isinstance(entries, dict) else entries or []
                link = next((entry.get("link") for entry in listed if label(entry, "im:rating")), None)
                reviews = parse_ios(entries, country)
                if not reviews:
                    break
                found += [(review, ios_link(link, country, ios_id)) for review in reviews]
                self.sleep(0.5)
        return found

    def android(self, package: str) -> list[tuple[Review, str]]:
        found: list[tuple[Review, str]] = []
        for country in self.android_countries:
            items: list[dict] = []
            token = None
            while len(items) < ANDROID_MAX:
                batch, token = self.play.reviews(package, lang="en", country=country, sort=newest_sort(),
                                                 count=min(ANDROID_PAGE, ANDROID_MAX - len(items)), continuation_token=token)
                items += batch
                if not batch or token is None:
                    break
                self.sleep(1.0)
            found += [(review, f"https://play.google.com/store/apps/details?id={package}&reviewId={review.review_id}")
                      for review in parse_play(items, country)]
        return found

    def sync(self, session: Session, app: TrackedApp, store: str) -> list[RawComplaint]:
        """Reads the store, saves every review (new or edited), returns the low-rated ones as complaints."""
        store_id = self.store_id(session, app, store)
        if not store_id:
            return []  # not listed there under its name; Settings says so
        read = self.ios(store_id) if store == "app_store" else self.android(store_id)
        save(session, app, read)
        complaints: dict[tuple[str, str], RawComplaint] = {}
        for review, url in read:
            if review.rating > COMPLAINT_STARS or not review.text:
                continue
            complaints.setdefault((review.author, review.text), RawComplaint(
                url=url, author=review.author, posted_at=review.review_date, text=review.text,
                summary=review.title or review.text[:60], severity=SEVERITY.get(review.rating, 1),
                source="" if store == "app_store" else "google_play",
            ))
        return list(complaints.values())


def save(session: Session, app: TrackedApp, read: list[tuple[Review, str]]) -> int:
    """Insert new reviews; update ones whose author edited them. Returns how many were new."""
    stores = {review.store for review, _url in read}
    known = {(row.store, row.review_id): row for row in session.exec(
        select(StoreReview).where(StoreReview.app_id == app.id, StoreReview.store.in_(stores)))} if stores else {}  # type: ignore[attr-defined]
    new = 0
    for review, _url in read:
        key = (review.store, review.review_id)
        row = known.get(key)
        if row is None:
            row = StoreReview(app_id=app.id, **review.__dict__)
            known[key] = row
            new += 1
        else:
            row.rating, row.title, row.text = review.rating, review.title, review.text
            row.developer_reply, row.thumbs_up = review.developer_reply, review.thumbs_up
            row.fetched_at = datetime.now(timezone.utc)
        session.add(row)
    session.commit()
    return new


def rating_stats(session: Session, app_ids: Optional[list[int]] = None, days: int = 30, now: Optional[datetime] = None) -> list[dict]:
    """Per app and store, reviews posted in the last `days`: how many, average stars, share of 1-2 stars, share answered."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    apps = {app.id: app.name for app in session.exec(select(TrackedApp))}
    groups: dict[tuple[int, str], list[StoreReview]] = {}
    for row in session.exec(select(StoreReview)):
        posted = row.review_date if row.review_date.tzinfo else row.review_date.replace(tzinfo=timezone.utc)
        if posted >= since and (app_ids is None or row.app_id in app_ids):
            groups.setdefault((row.app_id, row.store), []).append(row)
    stats = []
    for (app_id, store), rows in groups.items():
        count = len(rows)
        stats.append({
            "app": apps.get(app_id, "Unknown"), "store": store, "count": count,
            "average": round(sum(row.rating for row in rows) / count, 2),
            "low_share": round(100 * sum(1 for row in rows if row.rating <= 2) / count, 1),
            "replied_share": round(100 * sum(1 for row in rows if row.developer_reply) / count, 1),
        })
    stats.sort(key=lambda row: (row["app"], row["store"]))
    return stats


CSV_COLUMNS = ("store", "review_id", "competitor", "app_id", "country", "rating", "title", "text", "author", "app_version",
               "review_date", "thumbs_up", "developer_reply", "fetched_at")


def export_csv(session: Session, app: Optional[TrackedApp] = None) -> str:
    """The reference project's CSV columns; app_id is the store's own ID, as there."""
    apps = {item.id: item for item in session.exec(select(TrackedApp))}
    query = select(StoreReview).order_by(StoreReview.review_date.desc())  # type: ignore[attr-defined]
    if app is not None:
        query = query.where(StoreReview.app_id == app.id)
    out = io.StringIO()
    writer = csv_safe.writer(out)
    writer.writerow(CSV_COLUMNS)
    for row in session.exec(query):
        owner = apps.get(row.app_id)
        store_id = (owner.ios_id if row.store == "app_store" else owner.android_package) if owner else ""
        writer.writerow([row.store, row.review_id, owner.name if owner else "", store_id, row.country, row.rating, row.title, row.text,
                         row.author, row.app_version, row.review_date.isoformat(), row.thumbs_up, row.developer_reply,
                         row.fetched_at.isoformat()])
    return out.getvalue()


def store_ids(app: TrackedApp) -> dict[str, str]:
    """What the next run will read: the saved IDs, else the known ones. Empty means it will look the app up by name."""
    known = KNOWN_STORE_IDS.get(app.name_key, ("", ""))
    return {"app_store": app.ios_id or known[0], "google_play": app.android_package or known[1]}
