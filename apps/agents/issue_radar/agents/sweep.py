"""The search sweep: the same fixed searches for every app and across the market, read in passages.

No agent decides what to search. Each search returns pages (with their text when the search tool can read them), each
page is cut into passages, and a passage is kept when it sounds like a problem and concerns the app. The model only sees
what is kept, 20 at a time, when complaints are grouped into issues; that step also drops what is not a real complaint.
"""

import re
from datetime import datetime, timezone
from typing import Callable, Optional

from ..quality import fix_mojibake, reads_like_a_complaint
from . import RawComplaint
from .reddit import looks_like_a_problem, names
from .retry import StopRequested
from .search import SearchHit, SearchTool

APP_QUERIES = (
    "{app} review",
    "my experience with {app}",
    "{app} problems",
    "{app} complaints",
    "{app} pricing",
    "{app} limitations",
    "is {app} worth it reddit",
    "{app} quora",
)

MARKET_QUERIES = (
    "ai agent builder experience",
    "worst ai agent builder",
    "no code ai agent regret",
    "workflow automation tool problems reddit",
    "ai agent platform review g2",
)

RESULTS_PER_QUERY = 8
PASSAGES_PER_PAGE = 15
PASSAGE_CHARS = 1200

SITES = {
    "reddit": ("reddit.com",),
    "quora": ("quora.com",),
    "youtube": ("youtube.com", "youtu.be"),
    "review_sites": ("trustpilot.com", "sitejabber.com", "consumeraffairs.com", "pissedconsumer.com", "apps.apple.com", "play.google.com"),
}


def source_of(url: str) -> str:
    host = re.sub(r"^https?://", "", url).split("/")[0].lower()
    for source, domains in SITES.items():
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return source
    return "web"


def passages(text: str, strict: bool = False) -> list[str]:
    """Paragraphs that sound like a problem; long ones are cut. `strict` (pages outside the forums and review sites) also
    needs them to read like someone's complaint, not an article, a guide or terms."""
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    kept: list[str] = []
    for block in blocks:
        block = fix_mojibake(re.sub(r"\s+", " ", block))[:PASSAGE_CHARS]
        if looks_like_a_problem(block) and (not strict or reads_like_a_complaint(block)):
            kept.append(block)
        if len(kept) >= PASSAGES_PER_PAGE:
            break
    return kept


def hit_time(hit: SearchHit) -> datetime:
    try:
        return datetime.fromisoformat(hit.published.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)  # most results carry no date; when it was found is the best we know


def read_hit(hit: SearchHit) -> list[str]:
    return passages(hit.raw or hit.text, strict=source_of(hit.url) == "web")


def item(hit: SearchHit, text: str) -> RawComplaint:
    return RawComplaint(url=hit.url, author="", posted_at=hit_time(hit), text=text, summary=hit.title[:60] or text[:60], source=source_of(hit.url))


def sweep_app(
    search: SearchTool, app_name: str, aliases: tuple[str, ...] = (), should_stop: Callable[[], bool] = lambda: False,
    extra: tuple[str, ...] = (),
) -> list[RawComplaint]:
    """Every fixed search for one app, then a focus app's own searches (`extra`). A passage counts when it names the app
    under any spelling, or its page's title or address does."""
    spellings = [app_name, *aliases]
    found: dict[str, RawComplaint] = {}
    for query in [template.format(app=app_name) for template in APP_QUERIES] + list(extra):
        if should_stop():
            raise StopRequested()
        for hit in search.search(query, max_results=RESULTS_PER_QUERY):
            page_about_app = bool(names(f"{hit.title} {hit.url.replace('-', ' ').replace('/', ' ')}", spellings))
            for text in read_hit(hit):
                if page_about_app or names(text, spellings):
                    found.setdefault(text.lower(), item(hit, text))
    return list(found.values())


def sweep_market(
    search: SearchTool, apps: list[str], should_stop: Callable[[], bool] = lambda: False
) -> list[tuple[str, RawComplaint]]:
    """Searches with no app name. A passage is filed under the first watchlist app it names; one naming none is left out."""
    found: dict[str, tuple[str, RawComplaint]] = {}
    for query in MARKET_QUERIES:
        if should_stop():
            raise StopRequested()
        for hit in search.search(query, max_results=RESULTS_PER_QUERY):
            for text in read_hit(hit):
                named: Optional[list[str]] = names(text, apps)
                if named:
                    found.setdefault(text.lower(), (named[0], item(hit, text)))
    return list(found.values())
