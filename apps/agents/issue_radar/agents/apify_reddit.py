"""Reddit through Apify, now that Reddit only gives API keys to apps it approves.

The actor is automation-lab's Reddit Scraper (https://apify.com/automation-lab/reddit-scraper), run with the user's own
Apify token. One run per app: a search for the app's name over the last year, with the comments on each post. Apify bills
per post and per comment (about $1.15 per 1,000 posts and $0.75 per 1,000 comments when this was written), so a run is
capped at POSTS posts with up to COMMENTS_PER_POST comments each: at most a few hundred results, well under a dollar per
app. Only posts and comments that sound like a problem with the app are kept, newest first, as with the other sources.
"""

from datetime import datetime, timezone
from typing import Iterable, Optional
from urllib.parse import quote

import httpx

from .. import usage
from . import RawComplaint
from .reddit import MAX_ITEMS, looks_like_a_problem, names, reddit_url
from .search import YEAR, Lookback, span

ACTOR = "automation-lab~reddit-scraper"
API = "https://api.apify.com/v2"
POSTS = 20  # posts per search and run, the most relevant in the last year
FOCUS_POSTS = 40  # focus apps (focus.py) read deeper: more posts per search, plus their own subreddits
COMMENTS_PER_POST = 15
WAIT_SECONDS = 60  # each check on a run waits this long for it to finish (Apify allows up to 60)
MAX_CHECKS = 25  # about 25 minutes: a deep read of a focus app's subreddits takes longer than Apify's 5-minute direct wait
DONE = ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT")


class ApifyError(RuntimeError):
    """A run Apify refused or couldn't finish, said so the run history explains it."""


def subreddit_search(subreddit: str, app_name: str, lookback: Lookback = YEAR) -> str:
    """A search inside one subreddit, as a Reddit address the actor reads as a source of its own."""
    return f"https://www.reddit.com/r/{subreddit}/search/?q={quote(chr(34) + app_name + chr(34))}&restrict_sr=1&sort=relevance&t={span(lookback) or 'all'}"


def actor_input(
    app_name: str, aliases: Iterable[str] = (), lookback: Lookback = YEAR, subreddits: Iterable[str] = (), focus: bool = False
) -> dict:
    """`lookback` in days: Reddit's narrowest time filter that reaches that far, or all time past a year. A focus app
    is searched under every spelling, inside its own subreddits too, and reads more posts per search."""
    spellings = [app_name, *aliases]
    searched = [name for name in spellings if "." not in name] if focus else [app_name]  # web addresses don't search well
    urls = [subreddit_search(subreddit, app_name, lookback) for subreddit in subreddits] if focus else []
    return {
        "searchQueries": [f'"{name}"' for name in searched],
        **({"urls": urls} if urls else {}),
        "sort": "relevance",
        "timeFilter": span(lookback) or "all",
        "maxPostsPerSource": FOCUS_POSTS if focus else POSTS,  # per search and per subreddit
        "includeComments": True,
        "maxCommentsPerPost": COMMENTS_PER_POST,
        "commentDepth": 2,
        "includeNsfw": False,
        "filterKeywords": spellings,
        "filterKeywordMode": "any",
        "deduplicatePosts": True,
    }


def posted(record: dict) -> datetime:
    try:
        return datetime.fromisoformat(str(record.get("createdAt", "")).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)


def as_items(records: list[dict], app_name: str, aliases: Iterable[str] = ()) -> list[RawComplaint]:
    """Posts and comments that sound like a problem and concern the app: they name it, or sit under a post that does."""
    spellings = [app_name, *aliases]
    titles = {str(record.get("id")): str(record.get("title") or "") for record in records if record.get("type") == "post"}
    items: dict[str, RawComplaint] = {}
    for record in records:
        if record.get("type") == "post":
            text = f"{record.get('title') or ''}\n{record.get('selfText') or ''}".strip()
            thread = text
        elif record.get("type") == "comment":
            text = str(record.get("body") or "").strip()
            thread = str(record.get("postTitle") or titles.get(str(record.get("postId")), ""))
        else:
            continue
        if text in ("[deleted]", "[removed]") or not looks_like_a_problem(text):
            continue
        if not (names(text, spellings) or names(thread, spellings)):
            continue
        url = reddit_url(str(record.get("permalink") or record.get("url") or ""))
        items[url] = RawComplaint(
            url=url, author=str(record.get("author") or ""), posted_at=posted(record), text=text[:1200],
            summary=text.splitlines()[0][:60], source="reddit",
        )
    return sorted(items.values(), key=lambda item: item.posted_at, reverse=True)[:MAX_ITEMS]


def run_cost(run: dict) -> Optional[float]:
    """What a finished run cost in dollars, as Apify reports it: its total, which already includes the actor's charged
    events (Apify's API reference: "what you actually pay"), or, when a run gives no total, its charged events at their
    prices. None when the run says neither, so its results are priced per result instead."""
    usage_usd = run.get("usageTotalUsd")
    if isinstance(usage_usd, (int, float)):
        return round(float(usage_usd), 6)
    total, known = 0.0, False
    events = run.get("chargedEventCounts") or {}
    prices = ((run.get("pricingInfo") or {}).get("pricingPerEvent") or {}).get("actorChargeEvents") or {}
    if isinstance(events, dict) and isinstance(prices, dict):
        for event, count in events.items():
            price = (prices.get(event) or {}).get("eventPriceUsd") if isinstance(prices.get(event), dict) else None
            if isinstance(count, (int, float)) and isinstance(price, (int, float)):
                total, known = total + count * price, True
    return round(total, 6) if known else None


class ApifyReddit:
    """Starts the actor, checks on it until it finishes, then reads what it found. A run that takes too long is stopped,
    and the posts it found by then are kept: they are already paid for."""

    def __init__(self, token: str, http: httpx.Client | None = None):
        self.token = token
        self.http = http or httpx.Client(timeout=WAIT_SECONDS + 30)

    def call(self, method: str, path: str, **kwargs) -> httpx.Response:
        response = self.http.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {self.token}"}, timeout=WAIT_SECONDS + 30, **kwargs)
        if response.status_code == 401:
            raise ApifyError("Apify refused the token. Check the Apify token in Settings.")
        if response.status_code == 402:
            raise ApifyError("Apify's credit is used up, so Reddit was skipped. Add credit on Apify, or wait for next month's free credit.")
        if response.status_code >= 400:
            raise ApifyError(f"Apify answered {response.status_code}, so Reddit was skipped this time.")
        return response

    @staticmethod
    def run_of(response: httpx.Response) -> dict:
        data = response.json().get("data") if isinstance(response.json(), dict) else None
        if not isinstance(data, dict) or not data.get("id"):
            raise ApifyError("Apify sent back a run it couldn't describe, so Reddit was skipped this time.")
        return data

    def run(
        self, app_name: str, aliases: Iterable[str] = (), lookback: Lookback = YEAR, subreddits: Iterable[str] = (), focus: bool = False
    ) -> list[dict]:
        run = self.run_of(self.call(
            "POST", f"/acts/{ACTOR}/runs", params={"waitForFinish": WAIT_SECONDS}, json=actor_input(app_name, aliases, lookback, subreddits, focus),
        ))
        checks = 0
        while run.get("status") not in DONE and checks < MAX_CHECKS:
            run = self.run_of(self.call("GET", f"/actor-runs/{run['id']}", params={"waitForFinish": WAIT_SECONDS}))
            checks += 1
        if run.get("status") not in DONE:
            self.call("POST", f"/actor-runs/{run['id']}/abort")  # stop paying for it; what it found so far is read below
        data = self.call("GET", f"/datasets/{run.get('defaultDatasetId', '')}/items", params={"clean": "true", "format": "json"}).json()
        records = [record for record in data if isinstance(record, dict)] if isinstance(data, list) else []
        usage.record("apify", len(records), run_cost(run))
        if not records and run.get("status") in ("FAILED", "TIMED-OUT"):
            raise ApifyError(f"The Reddit search on Apify ended as {str(run['status']).lower()}. The next run tries again.")
        return records

    def collect(
        self, app_name: str, aliases: Iterable[str] = (), lookback: Lookback = YEAR, subreddits: Iterable[str] = (), focus: bool = False
    ) -> list[RawComplaint]:
        return as_items(self.run(app_name, aliases, lookback, subreddits, focus), app_name, aliases)
