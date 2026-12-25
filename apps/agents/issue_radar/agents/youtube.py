"""YouTube comments through the official YouTube Data API v3, with the user's own free API key.

Quota: a video search costs 100 units and a page of comments 1, out of 10,000 free units a day, so a daily run over a few
apps stays well inside it.
"""

from datetime import datetime, timezone
from typing import Callable, Optional

import httpx

from .. import usage
from . import RawComplaint
from .reddit import looks_like_a_problem, names
from .retry import StopRequested

API = "https://www.googleapis.com/youtube/v3"
APP_VIDEO_QUERIES = ("{app} review", "{app} app problems")
MARKET_VIDEO_QUERIES = ("no code ai agent builder review", "best ai agent builder")
VIDEOS_PER_QUERY = 4
FOCUS_VIDEO_QUERIES = 3  # a YouTube search costs 100 of the 10,000 daily quota units
COMMENTS_PER_VIDEO = 100


class YouTubeRefused(Exception):
    pass


QUOTA_UNITS = {"search": 100}  # every other call this app makes costs 1 unit


class YouTubeClient:
    def __init__(self, api_key: str, http: Optional[httpx.Client] = None):
        self.api_key = api_key
        self.http = http or httpx.Client(timeout=30)

    def get(self, path: str, params: dict) -> dict:
        response = self.http.get(f"{API}/{path}", params={**params, "key": self.api_key})
        usage.record("youtube", QUOTA_UNITS.get(path, 1), cost=0.0)
        if response.status_code in (400, 403):
            reasons = [e.get("reason", "") for e in response.json().get("error", {}).get("errors", [])] if response.content else []
            if "quotaExceeded" in reasons:
                raise YouTubeRefused("YouTube's daily quota for this key is used up. It resets at midnight Pacific time.")
            if "commentsDisabled" in reasons:
                return {"items": []}
            raise YouTubeRefused("YouTube refused the API key. Check it in Settings, and that the YouTube Data API v3 is enabled for it.")
        response.raise_for_status()
        return response.json()

    def videos(self, query: str) -> list[tuple[str, str]]:
        body = self.get("search", {"part": "snippet", "type": "video", "q": query, "maxResults": VIDEOS_PER_QUERY,
                                   "order": "relevance", "relevanceLanguage": "en"})
        return [(item["id"]["videoId"], item["snippet"].get("title", "")) for item in body.get("items", []) if item.get("id", {}).get("videoId")]

    def comments(self, video_id: str) -> list[dict]:
        body = self.get("commentThreads", {"part": "snippet", "videoId": video_id, "maxResults": COMMENTS_PER_VIDEO,
                                           "order": "relevance", "textFormat": "plainText"})
        found = []
        for thread in body.get("items", []):
            top = thread.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
            found.append({"id": thread.get("id", ""), **top})
        return found


def as_item(video_id: str, comment: dict) -> RawComplaint:
    try:
        posted = datetime.fromisoformat(str(comment.get("publishedAt", "")).replace("Z", "+00:00"))
    except ValueError:
        posted = datetime.now(timezone.utc)
    text = str(comment.get("textOriginal") or comment.get("textDisplay") or "").strip()
    return RawComplaint(
        url=f"https://www.youtube.com/watch?v={video_id}&lc={comment.get('id', '')}", author=str(comment.get("authorDisplayName") or ""),
        posted_at=posted, text=text[:1200], summary=text[:60], source="youtube",
    )


def problem_comments(client: YouTubeClient, query: str, about: Callable[[str, str], list[str]]) -> list[tuple[str, RawComplaint]]:
    found = []
    for video_id, title in client.videos(query):
        for comment in client.comments(video_id):
            text = str(comment.get("textOriginal") or "")
            if looks_like_a_problem(text):
                for app in about(text, title)[:1]:
                    found.append((app, as_item(video_id, comment)))
    return found


def collect_youtube(
    client: YouTubeClient, app_name: str, should_stop: Callable[[], bool] = lambda: False,
    aliases: tuple[str, ...] = (), extra: tuple[str, ...] = (),
) -> list[RawComplaint]:
    """Problem comments on videos about the app (the title names it), or comments that name it. A focus app adds its own
    searches (`extra`, the first FOCUS_VIDEO_QUERIES of them, since each costs YouTube quota)."""
    spellings = [app_name, *aliases]
    found: dict[str, RawComplaint] = {}
    about = lambda text, title: [app_name] if names(text, spellings) or names(title, spellings) else []  # noqa: E731
    for query in [template.format(app=app_name) for template in APP_VIDEO_QUERIES] + list(extra[:FOCUS_VIDEO_QUERIES]):
        if should_stop():
            raise StopRequested()
        for _app, item in problem_comments(client, query, about):
            found.setdefault(item.url, item)
    return list(found.values())


def youtube_market(client: YouTubeClient, apps: list[str], should_stop: Callable[[], bool] = lambda: False) -> list[tuple[str, RawComplaint]]:
    found: dict[str, tuple[str, RawComplaint]] = {}
    for query in MARKET_VIDEO_QUERIES:
        if should_stop():
            raise StopRequested()
        for app, item in problem_comments(client, query, lambda text, _title: names(text, apps)):
            found.setdefault(item.url, (app, item))
    return list(found.values())
