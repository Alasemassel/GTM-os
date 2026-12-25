"""Reddit through its official API (https://www.reddit.com/dev/api), signed in with the user's own app credentials.

Web search only ever shows a thread's title and a snippet. The API returns whole threads with every comment, which is where
most complaints are. Collecting is plain code with no model calls: a keyword filter keeps likely problems, and the batch
grouping step later drops whatever is not a real complaint.
"""

import re
import time
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional

import httpx

from . import RawComplaint

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API = "https://oauth.reddit.com"
USER_AGENT = "python:issue-radar:0.1 (personal complaint research)"

THREADS_PER_APP = 25  # the busiest threads naming the app get their comments read
MAX_ITEMS = 150  # per app per run: newest first, so a daily run keeps up without flooding the model
MIN_CHARS = 25

# Market-wide searches with no app name: they find problems with apps not on the watchlist yet, and complaints about
# watchlist apps that never name them in a title.
MARKET_QUERIES = (
    "ai agent builder problem",
    "automation tool too expensive",
    "zapier alternative because",
    "n8n workflow keeps failing",
    "no code ai agent disappointed",
    "switched automation platform because",
)

# Signs of actual trouble. Topic words alone (pricing, credits, support) are not enough: review articles are full of them.
PAIN = re.compile(
    r"\b(stuck|frozen|freez\w*|locked|lock(ed)? out|pending|on hold|held|overcharg\w*|charged|hidden (fee|charge|cost)s?|"
    r"too (high|expensive|much|slow|long)|(fees?|charges?|costs?) (are|is|were|was) (high|crazy|insane|ridiculous)|"
    r"(never|nobody|no one) (answer|respond|repl|call|got back|help)\w*|no (answer|response|reply|help)|ignored|"
    r"still (not|no|waiting|haven'?t|hasn'?t)|waiting (for|since)|taking forever|took (forever|ages)|delay\w*|"
    r"bug\w*|glitch\w*|crash\w*|error\w*|broken|doesn'?t work|not working|keeps? (crashing|logging|failing)|"
    r"can'?t|cannot|couldn'?t|unable|won'?t let|refus\w*|rejected|declined|"
    r"problem\w*|issue\w*|terrible|awful|horrible|worst|bad (experience|service|support)|poor|scam\w*|fraud\w*|"
    r"frustrat\w*|disappoint\w*|annoy\w*|ridiculous|unacceptable|nightmare|regret\w*|mistake|"
    r"refund\w*|missing|lost (money|my|data|work)|wasted|misleading|rip ?off|hallucinat\w*|"
    r"closed my|close my account|cancel(l?ed)? my|switched (to|from|away)|left (them|for)|moved (away|off)|"
    r"complain\w*|avoid|warning|beware)\b",
    re.IGNORECASE,
)
TOPIC = re.compile(
    r"\b(pric\w*|credits?|tasks?|operations?|executions?|billing|subscription|support|customer service|account|"
    r"workflows?|zaps?|scenarios?|agents?|integrations?|connectors?|api|webhooks?|self.?host\w*|\d+ (business )?(days|weeks|months))\b",
    re.IGNORECASE,
)
FIRST_PERSON = re.compile(r"\b(i|i'm|i've|i'd|my|me|mine)\b", re.IGNORECASE)


def reddit_url(permalink: str) -> str:
    """A post's address. Reddit's API gives a path (/r/x/comments/...); Apify gives the whole address."""
    return permalink if permalink.startswith(("http://", "https://")) else "https://www.reddit.com" + permalink


def looks_like_a_problem(text: str) -> bool:
    """A sign of trouble, or someone's own case about a topic that usually means trouble. Loose on purpose: the
    grouping step drops what is not a real complaint. This only keeps the obvious noise away from the model."""
    if len(text.strip()) < MIN_CHARS:
        return False
    return bool(PAIN.search(text) or (FIRST_PERSON.search(text) and TOPIC.search(text)))


def names(text: str, apps: Iterable[str]) -> list[str]:
    """The apps a text names, as whole words, in the order given."""
    return [app for app in apps if re.search(rf"(?<!\w){re.escape(app)}(?!\w)", text, re.IGNORECASE)]


class RedditRefused(Exception):
    pass


class RedditClient:
    def __init__(self, client_id: str, client_secret: str, http: Optional[httpx.Client] = None, clock: Callable[[], float] = time.time):
        self.client_id, self.client_secret = client_id, client_secret
        self.http = http or httpx.Client(timeout=30)
        self.clock = clock
        self.token = ""
        self.expires = 0.0

    def sign_in(self) -> str:
        if self.token and self.clock() < self.expires - 60:
            return self.token
        response = self.http.post(
            TOKEN_URL, data={"grant_type": "client_credentials"}, auth=(self.client_id, self.client_secret),
            headers={"User-Agent": USER_AGENT},
        )
        if response.status_code in (401, 403):
            raise RedditRefused("Reddit refused the app credentials. Check the Reddit client ID and secret in Settings.")
        response.raise_for_status()
        body = response.json()
        if "access_token" not in body:
            raise RedditRefused("Reddit refused the app credentials. Check the Reddit client ID and secret in Settings.")
        self.token, self.expires = body["access_token"], self.clock() + float(body.get("expires_in", 3600))
        return self.token

    def get(self, path: str, params: dict) -> object:
        headers = {"Authorization": f"Bearer {self.sign_in()}", "User-Agent": USER_AGENT}
        response = self.http.get(API + path, params={**params, "raw_json": 1}, headers=headers)
        response.raise_for_status()
        return response.json()

    def search(self, query: str, limit: int = 100) -> list[dict]:
        body = self.get("/search", {"q": query, "sort": "new", "t": "year", "limit": limit, "type": "link"})
        return [child["data"] for child in body["data"]["children"] if child.get("kind") == "t3"]  # type: ignore[index]

    def comments(self, post_id: str, limit: int = 300) -> list[dict]:
        body = self.get(f"/comments/{post_id}", {"limit": limit, "sort": "new"})
        listing = body[1]["data"]["children"] if isinstance(body, list) and len(body) > 1 else []
        found: list[dict] = []
        walk(listing, found)
        return found


def walk(children: list, found: list[dict]) -> None:
    """Every comment in a thread, replies included. "more" stubs (unloaded replies) are skipped."""
    for child in children:
        if child.get("kind") != "t1":
            continue
        found.append(child["data"])
        replies = child["data"].get("replies")
        if isinstance(replies, dict):
            walk(replies.get("data", {}).get("children", []), found)


def as_item(data: dict, text: str, mentions: list[str]) -> RawComplaint:
    posted = datetime.fromtimestamp(float(data.get("created_utc", 0)), tz=timezone.utc)
    return RawComplaint(
        url=reddit_url(str(data.get("permalink", ""))), author=str(data.get("author") or ""), posted_at=posted,
        text=text.strip()[:1200], summary=text.strip().splitlines()[0][:60], mentions=mentions,
    )


def thread_items(reddit: RedditClient, posts: list[dict], about: Callable[[str, dict], list[str]], threads: int) -> list[RawComplaint]:
    """Problem posts and comments. `about(text, post)` names the apps an item concerns; an item about none is skipped."""
    items: list[RawComplaint] = []
    for post in posts:
        text = f"{post.get('title', '')}\n{post.get('selftext', '')}".strip()
        if looks_like_a_problem(text) and about(text, post):
            items.append(as_item(post, text, []))
    busiest = sorted((p for p in posts if p.get("num_comments", 0) > 0), key=lambda p: -p.get("num_comments", 0))[:threads]
    for post in busiest:
        for found in reddit.comments(str(post["id"])):
            body = str(found.get("body") or "")
            if body in ("[deleted]", "[removed]") or not looks_like_a_problem(body):
                continue
            if about(body, post):
                items.append(as_item(found, body, []))
    return items


def collect_reddit(reddit: RedditClient, app_name: str, aliases: Iterable[str] = ()) -> list[RawComplaint]:
    """Threads naming the app, and the comments in them. A comment counts when it names the app, or sits in a thread
    about the app (the title names it, or it is the app's own subreddit)."""
    spellings = [app_name, *aliases]

    def about(text: str, post: dict) -> list[str]:
        own_subreddit = str(post.get("subreddit", "")).lower() in {s.lower().replace(" ", "") for s in spellings}
        thread = f"{post.get('title', '')}\n{post.get('selftext', '')}"
        return [app_name] if names(text, spellings) or names(thread, spellings) or own_subreddit else []

    posts = reddit.search(f'"{app_name}"')
    items = thread_items(reddit, posts, about, THREADS_PER_APP)
    unique = {item.url: item for item in items}
    return sorted(unique.values(), key=lambda item: item.posted_at, reverse=True)[:MAX_ITEMS]


def collect_market(reddit: RedditClient, apps: list[str], threads_per_query: int = 5) -> list[tuple[str, RawComplaint]]:
    """Searches with no app name. Each complaint is filed under the first watchlist app it names; one that names none
    is left out, since there is no app to file it under."""
    found: dict[str, tuple[str, RawComplaint]] = {}
    for query in MARKET_QUERIES:
        posts = reddit.search(query, limit=50)
        for item in thread_items(reddit, posts, lambda text, _post: names(text, apps), threads_per_query):
            named = names(item.text, apps)
            if named and item.url not in found:
                found[item.url] = (named[0], item)
    return list(found.values())
