"""What the finders share: their search and AI (RealFinder), and reading a model's reply: the JSON rows in it, the
search result each row cites, and the date a row gives."""

import json
import re
from datetime import date
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Optional

import httpx
from sqlmodel import Session

from .agents.search import SearchHit, Window

DEEP_SEARCHES = 4  # searches one deep agent task may make


def find_date(said: str, published: str) -> Optional[date]:
    """The deal's date from the AI ("2024-03-05", "2024-03" or "2024"), else the page's publish date."""
    for text in (said or "", published or ""):
        found = re.match(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?(?!\d)", text.strip())
        if found:
            try:
                return date(int(found.group(1)), int(found.group(2) or 1), int(found.group(3) or 1))
            except ValueError:
                continue
    try:  # news feeds write "Wed, 24 Apr 2024 10:00:00 GMT"
        return parsedate_to_datetime(published).date() if published else None
    except (TypeError, ValueError, IndexError):
        return None


def precision(said: str) -> str:
    """How exactly the AI dated a deal: day, month or year."""
    said = said.strip()
    if re.fullmatch(r"\d{4}", said):
        return "year"
    return "month" if re.fullmatch(r"\d{4}-\d{2}", said) else "day"


def within(day: date, window: Window, exactness: str = "day") -> bool:
    start, end = window
    if exactness == "year":  # "2024" is in a window that touches 2024
        return start.year <= day.year <= end.year
    if exactness == "month":  # "2024-03" is in a window that touches March 2024
        return (start.year, start.month) <= (day.year, day.month) <= (end.year, end.month)
    return start <= day <= end


def parse_rows(reply: str) -> list[dict[str, Any]]:
    """The JSON array in a reply. ValueError when there is none."""
    try:
        rows = json.loads(reply[reply.find("[") : reply.rfind("]") + 1])
    except json.JSONDecodeError as error:
        raise ValueError("The reply has no JSON array.") from error
    if not isinstance(rows, list):
        raise ValueError("The reply has no JSON array.")
    return [row for row in rows if isinstance(row, dict)]


def cited(row: dict[str, Any], hits: list[SearchHit]) -> Optional[SearchHit]:
    """The result a row cites: by number (fixed steps) or by url (deep agent). None for anything not in the results."""
    n, url = row.get("n"), str(row.get("url", "")).strip()
    if isinstance(n, int) and 1 <= n <= len(hits):
        return hits[n - 1]
    return next((hit for hit in hits if url and hit.url == url), None)


class RealFinder:
    """The radar's own search chain and AI providers, for the finders (events, content, Starter Pack)."""

    def __init__(self, agent: Any, http: Optional[httpx.Client] = None):
        self.agent = agent
        self.http = http or httpx.Client(headers={"User-Agent": "IssueRadar/0.1"}, follow_redirects=True)
        self.notes: list[str] = agent.notes

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]:
        return self.agent.search.search(query, include_domains, max_results, when=when)

    def ask(self, prompt: str) -> str:
        return self.agent.ask(prompt)

    def spend_note(self) -> str:
        return str(self.agent.spend_note())

    def research(
        self, system_prompt: str, task: str, when: Optional[Window], should_stop: Callable[[], bool],
        max_searches: int = DEEP_SEARCHES, max_reads: int = 0, skip: tuple[str, ...] = (),
    ) -> Any:
        """One deep agent task (see agents/deep.py): its reply and every search result it saw."""
        from .agents.deep import investigate

        return investigate(
            self.agent, system_prompt, task, http=self.http, should_stop=should_stop, when=when,
            max_searches=max_searches, max_reads=max_reads, skip=skip,
        )


def build_finder(session: Session) -> RealFinder:
    from .agents.real import build_real_agent

    return RealFinder(build_real_agent(session))


class NoFinder:
    """Demo mode and tests that do not search: no results, and the AI finds nothing."""

    notes: list[str] = []

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]:
        return []

    def ask(self, prompt: str) -> str:
        return "[]"
