from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional, Protocol

from .. import usage

# Only results published between these dates, both included. Without it, the past year.
Window = tuple[date, date]
# How far back a search looks when it gives no dates, in days; None reads all time. The past year unless a run says
# otherwise: a first read reaches as far back as Settings says, later reads only back past the last one (freshness.py).
Lookback = Optional[int]
YEAR = 365
SPANS: tuple[tuple[int, str], ...] = ((1, "day"), (7, "week"), (31, "month"), (YEAR, "year"))


def span(days: Lookback) -> Optional[str]:
    """The narrowest of day, week, month and year that reaches `days` back; None past a year or for all time."""
    if days is None:
        return None
    return next((name for limit, name in SPANS if days <= limit), None)


@dataclass(frozen=True)
class SearchHit:
    url: str
    title: str
    text: str
    published: str = ""
    raw: str = ""  # the page's own text, when the search tool reads pages: a thread with its replies


class SearchTool(Protocol):
    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]: ...


def make_tavily(api_key: str):
    from tavily import TavilyClient

    return TavilyClient(api_key=api_key)


def make_firecrawl(api_key: str):
    from firecrawl import Firecrawl

    return Firecrawl(api_key=api_key, timeout=120, max_retries=1)


def make_ddgs():
    from ddgs import DDGS

    return DDGS()


TAVILY_CREDITS = 1  # a basic search


def firecrawl_credits(results: int, read: int) -> int:
    """Firecrawl bills a search 2 credits per 10 results (at least one ten), plus 1 credit for each page it reads."""
    return 2 * max(1, -(-results // 10)) + read


class TavilySearch:

    name = "Tavily"
    lookback: Lookback = YEAR

    def __init__(self, api_key: str):
        self.api_key = api_key

    RAW_CHARS = 12000

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]:
        # Page text comes with the same basic search: a forum thread arrives with its replies.
        options: dict = {"max_results": max_results, "search_depth": "basic", "include_raw_content": "text"}
        if when:  # a search between dates looks for news, which comes with each article's date
            options["start_date"], options["end_date"] = when[0].isoformat(), when[1].isoformat()
            options["topic"] = "news"
        else:
            if span(self.lookback):
                options["time_range"] = span(self.lookback)
            elif self.lookback is not None:  # further back than a year: from that date on
                options["start_date"] = (date.today() - timedelta(days=self.lookback)).isoformat()
        if include_domains:
            options["include_domains"] = include_domains
        response = make_tavily(self.api_key).search(query, **options)
        usage.record("tavily", TAVILY_CREDITS)
        return [
            SearchHit(
                url=item.get("url", ""), title=item.get("title", ""), text=item.get("content", ""),
                published=item.get("published_date", "") or "", raw=(item.get("raw_content") or "")[: self.RAW_CHARS],
            )
            for item in response.get("results", [])
        ]


class FirecrawlSearch:
    """Searches and reads each result page, so the sweep sees whole reviews and threads, not only snippets.
    Each result costs Firecrawl credits."""

    name = "Firecrawl"
    lookback: Lookback = YEAR
    PAGE_CHARS = 4000
    RAW_CHARS = 12000

    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]:
        from firecrawl.v2.types import ScrapeOptions

        options: dict = {
            "limit": max_results,
            "scrape_options": ScrapeOptions(formats=["markdown"], only_main_content=True),
        }
        tbs = self.tbs(when)
        if tbs:
            options["tbs"] = tbs
        if include_domains:
            options["include_domains"] = include_domains
        results = make_firecrawl(self.api_key).search(query, **options)
        found = list(results.web or [])
        read = sum(1 for item in found if getattr(item, "markdown", None) is not None)
        usage.record("firecrawl", firecrawl_credits(len(found), read))
        return [hit for hit in (self._hit(item) for item in found) if hit.url]

    def tbs(self, when: Optional[Window]) -> str:
        if when:
            return f"cdr:1,cd_min:{us_date(when[0])},cd_max:{us_date(when[1])}"
        if span(self.lookback):
            return f"qdr:{str(span(self.lookback))[0]}"
        if self.lookback is not None:  # further back than a year: a custom range up to today
            return f"cdr:1,cd_min:{us_date(date.today() - timedelta(days=self.lookback))},cd_max:{us_date(date.today())}"
        return ""  # all time

    def _hit(self, item) -> SearchHit:
        markdown = getattr(item, "markdown", None)
        if markdown is None:  # a plain result the search did not read
            return SearchHit(url=item.url or "", title=item.title or "", text=item.description or "")
        meta = item.metadata
        url = (meta.url or meta.source_url or "") if meta else ""
        return SearchHit(
            url=url,
            title=(meta.title or "") if meta else "",
            text=markdown.strip()[: self.PAGE_CHARS],
            published=(meta.published_time or "") if meta else "",
            raw=markdown.strip()[: self.RAW_CHARS],
        )


class DuckDuckGoSearch:
    """No key needed. Rate-limited and snippet-only, so it is the fallback."""

    name = "DuckDuckGo"
    lookback: Lookback = YEAR

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]:
        if include_domains:
            sites = " OR ".join(f"site:{domain}" for domain in include_domains)
            query = f"{query} ({sites})"
        if when:
            # Between dates: DuckDuckGo News, which dates each article. It only knows "past year" or all time, so
            # the caller checks each date against the window.
            news = make_ddgs().news(query, max_results=max_results, timelimit="y" if when[0] >= date.today() - timedelta(days=365) else None)
            return [
                SearchHit(url=row.get("url", ""), title=row.get("title", ""), text=row.get("body", ""), published=row.get("date", "") or "")
                for row in news
            ]
        rows = make_ddgs().text(query, max_results=max_results, timelimit=str(span(self.lookback))[0] if span(self.lookback) else None)
        return [SearchHit(url=row.get("href", ""), title=row.get("title", ""), text=row.get("body", "")) for row in rows]


def us_date(day: date) -> str:
    return f"{day.month}/{day.day}/{day.year}"


def failure_reason(error: Exception) -> str:
    text = str(error).lower()
    if "credit" in text or "402" in text or "payment" in text or "quota" in text:
        return "out of credits"
    if "429" in text or "rate limit" in text or "too many requests" in text:
        return "rate-limited"
    return "errors"


class SearchChain:
    """Every search tool with a key, in order: those with limits first, DuckDuckGo (no key, no cap) last.

    A search goes down the chain until a tool finds something. A tool that fails twice in a row (its credits are
    used up, most often) is skipped for the rest of the run, and the run says so in `notes`."""

    GIVE_UP_AFTER = 2

    def __init__(self, tools: list[SearchTool], notes: Optional[list[str]] = None):
        self.tools = tools
        self.notes: list[str] = notes if notes is not None else []
        self.failures = {id(tool): 0 for tool in tools}
        self.dropped: set[int] = set()

    def set_lookback(self, days: Lookback) -> None:
        """How far back every tool in the chain looks from now on, when a search gives no dates."""
        for tool in self.tools:
            if hasattr(tool, "lookback"):
                setattr(tool, "lookback", days)

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]:
        live = [tool for tool in self.tools if id(tool) not in self.dropped]
        last_error: Optional[Exception] = None
        for index, tool in enumerate(live):
            try:
                hits = tool.search(query, include_domains, max_results, when=when)
            except Exception as error:
                last_error = error
                self.failures[id(tool)] += 1
                if self.failures[id(tool)] >= self.GIVE_UP_AFTER and index < len(live) - 1:
                    self.dropped.add(id(tool))
                    after = live[index + 1]
                    reason = failure_reason(error)
                    note = (
                        f"{getattr(tool, 'name', 'A search tool')} stopped working ({reason}), "
                        f"so this run searched with {getattr(after, 'name', 'the next one')} instead."
                    )
                    if reason == "out of credits":
                        note += f" Add credits to {getattr(tool, 'name', 'it')}, or remove its key in Settings to skip it."
                    if note not in self.notes:  # each app's or country's chain shares the run's notes: say it once
                        self.notes.append(note)
                continue
            self.failures[id(tool)] = 0
            if hits:
                return hits
        if last_error is not None and all(id(tool) in self.dropped or self.failures[id(tool)] for tool in live):
            raise last_error  # every tool failed: the step fails and says why
        return []


class FallbackSearch:
    """Try the primary search; use the backup when it fails or finds nothing."""

    def __init__(self, primary: Optional[SearchTool], backup: SearchTool):
        self.primary, self.backup = primary, backup

    def set_lookback(self, days: Lookback) -> None:
        for tool in (self.primary, self.backup):
            if tool is not None and hasattr(tool, "lookback"):
                setattr(tool, "lookback", days)

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]:
        if self.primary is not None:
            try:
                hits = self.primary.search(query, include_domains, max_results, when=when)
                if hits:
                    return hits
            except Exception:
                pass
        return self.backup.search(query, include_domains, max_results, when=when)
