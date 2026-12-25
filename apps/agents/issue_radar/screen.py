"""Agent 2: screens every company in the SPUS ETF for deals with or in Israel between two dates.

For each company a deep agent (github.com/langchain-ai/deepagents) plans its own news searches within the dates
(Firecrawl, then Tavily, then DuckDuckGo) and reports the deals it reads in the results. When the model can't run the
agent, that company gets the fixed steps instead: two set searches, then one AI call over the results. A screen of a
month or less (every scheduled one) always uses the fixed steps, and asks the AI only about companies whose searches found
something. Each deal is kept with its kind, its date and the page it was read on. A deal whose
date falls outside the chosen dates is dropped, whatever the search returned.

Once every AI provider's daily limit is used up, the remaining companies are still searched, and keyword rules read the
results instead of the AI (see no_ai.py); those companies are marked, and a later screen with the same dates checks them
again with the AI. A screen that stops early (Stop) keeps what it checked. The next screen with the same dates
carries those companies over and checks only the rest.
"""

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Optional, Protocol

import httpx
from sqlmodel import Session, select

from .agents.retry import DailyLimitReached, StopRequested
from .agents.search import SearchHit, Window
from .models import ScreenCheck, ScreenFinding, ScreenListing, ScreenRun
from .no_ai import keyword_deals
from . import search_job
from .search_job import Noun, Outcome, Plan, Step

HOLDINGS_URL = "https://www.sp-funds.com/wp-content/uploads/data/TidalFG_Holdings_SPUS.csv"
# TechForPalestine's boycott dataset on GitHub: companies and brands with operations in Israel or in settlements, each
# with its sources. It is undated (last updated February 2024), so its entries are shown apart from dated deals.
LIST_NAME = "TechForPalestine boycott dataset"
LIST_URL = "https://raw.githubusercontent.com/TechForPalestine/boycott-israeli-consumer-goods-dataset/main/output/json/data.json"
LIST_REPO = "https://github.com/TechForPalestine/boycott-israeli-consumer-goods-dataset/blob/main/data"
LIST_KINDS = {"operations_in_israel": "operations", "operations_in_settlements": "settlements"}
# Brands the list files under another name than the fund's.
LIST_ALIASES = {"google": "alphabet"}
KINDS = {
    "government_military": "Government or military",
    "operations": "Operations in Israel",
    "israeli_company": "Israeli company",
    "settlements": "Settlements",
}
QUERIES = (
    '"{name}" Israel',
    '"{name}" Israel contract OR acquisition OR investment OR "R&D center" OR "Ministry of Defense"',
)
HITS_PER_QUERY = 8
MAX_HITS = 12
HIT_CHARS = 700

PROMPT = """You check whether a company made deals with Israel or in Israel. Below are search results about {name} ({ticker}).

{rules}

{results}"""

RULES = """Count as a deal anything in one of these kinds:
- government_military: a contract, sale or service for the Israeli government, the Israel Defense Forces or the Ministry of Defense
- operations: an office, R&D centre, factory or data centre opened or expanded in Israel, or new hiring there
- israeli_company: buying, investing in or partnering with an Israeli company or startup
- settlements: business activity in Israeli settlements in the occupied West Bank, East Jerusalem or the Golan Heights

Only deals by {name} itself or a company it owns, between {start} and {end}. The results were published in that
period, so a result that reports a deal as news counts: date it with the date the text gives, or else its published
date. Leave out results that only mention Israel in passing, opinion pieces without a deal, and deals the text dates
outside that period. Several results about the same deal: list each one.

Answer with only a JSON array, one item per deal, no other text. Each item: {{{cite}, "kind": one of
the kinds above, "date": "YYYY-MM-DD", or "YYYY-MM" or "YYYY" when that is all that is known, "summary": one plain
sentence saying what was agreed or done}}. Answer [] when no result describes such a deal."""

CITE_NUMBER = '"n": the result\'s number'
CITE_URL = '"url": the url of the search result that reports it, copied exactly'

DEEP_PROMPT = """You check whether one company made deals with Israel or in Israel. Use the search_web tool to look
for news about it: plan up to {searches} searches, for example the company's name with Israel, and with words such as
contract, acquisition, investment, R&D center, Ministry of Defense or settlements. Your searches only return news
published between the dates below. Read the results, then answer.

{rules}

Never invent a deal or a url: every item must come from a search result."""
DEEP_SEARCHES = 4
# A screen this short (every scheduled one: a week, or at most 30 days after a gap) searches first and asks the AI only
# about companies with news in it: most have none in a week, and one AI call reads a week's results about as well as a
# deep agent does, at a fraction of the cost.
QUICK_DAYS = 31


@dataclass(frozen=True)
class Holding:
    ticker: str
    name: str
    weight: float  # percent of the fund


class Screener(Protocol):
    """What a screen needs: the fund's holdings, a search that takes dates, and the AI."""

    notes: list[str]

    def holdings(self) -> list[Holding]: ...

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]: ...

    def ask(self, prompt: str) -> str: ...

    def public_list(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Listing:
    ticker: str
    kinds: list[str]
    links: list[str]
    url: str


def list_key(name: str) -> str:
    """A company's name reduced so "Procter & Gamble Co/The" and "Procter&Gamble" compare equal."""
    name = name.lower().replace("&", " and ")
    name = re.sub(r"\b(inc|corp|corporation|co|cos|company|ltd|plc|class [a-z]|the|holdings?|group|international|global)\b", " ", name)
    return re.sub(r"[^a-z0-9]", "", name)


def footnote_links(text: str) -> list[str]:
    return re.findall(r"\[\^\d+\]:\s*(https?://\S+)", text or "")


def match_list(data: dict[str, Any], holdings: list[Holding]) -> list[Listing]:
    """The fund's companies the list names, directly or as the owner of a listed brand."""
    by_key = {list_key(holding.name): holding for holding in holdings}

    def holding_for(name: str) -> Optional[Holding]:
        key = list_key(name.replace("-", " "))
        return by_key.get(LIST_ALIASES.get(key, key))

    found: dict[str, dict[str, Any]] = {}

    def note(holding: Holding, kinds: list[str], links: list[str], url: str) -> None:
        entry = found.setdefault(holding.ticker, {"kinds": set(), "links": [], "url": url})
        entry["kinds"].update(kinds)
        entry["links"].extend(link for link in links if link not in entry["links"])

    companies = data.get("companies") or {}
    for company in companies.values():
        holding = holding_for(str(company.get("name", ""))) or holding_for(str(company.get("id", "")))
        if holding:
            # A company the list names itself is listed for its operations in Israel; its brands may add settlements.
            note(holding, ["operations"], footnote_links(str(company.get("description", ""))), f"{LIST_REPO}/companies/{company.get('id')}.yaml")
    for brand in (data.get("brands") or {}).values():
        kinds = [LIST_KINDS[reason] for reason in brand.get("reasons") or [] if reason in LIST_KINDS]
        for stakeholder in brand.get("stakeholders") or []:
            holding = holding_for(str(stakeholder.get("id", "")))
            if holding:
                listed = holding.ticker in found
                note(holding, kinds, [] if listed else footnote_links(str(brand.get("description", ""))), f"{LIST_REPO}/brands/{brand.get('id')}.yaml")
    return [
        Listing(ticker, sorted(entry["kinds"]) or ["operations"], entry["links"][:5], entry["url"])
        for ticker, entry in sorted(found.items())
    ]


def save_listings(session: Session, screener: Screener, run: ScreenRun, holdings: list[Holding]) -> str:
    """The list's entries for this screen's companies. Returns a note when the list could not be read."""
    try:
        listings = match_list(screener.public_list(), holdings)
    except Exception:
        return "Couldn't read the TechForPalestine list on GitHub this time; the news search went ahead without it."
    for listing in listings:
        session.add(ScreenListing(
            run_id=run.id, ticker=listing.ticker, source=LIST_NAME, kinds=",".join(listing.kinds), links="\n".join(listing.links), url=listing.url,
        ))
    session.commit()
    return ""


def parse_holdings(text: str) -> list[Holding]:
    """The fund's daily holdings file: stocks only, not its cash line."""
    holdings = []
    for row in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
        ticker = (row.get("StockTicker") or "").strip()
        name = (row.get("SecurityName") or "").strip()
        if not ticker or not name or not re.fullmatch(r"[A-Z][A-Z0-9.\-]*", ticker):
            continue
        try:
            weight = float((row.get("Weightings") or "0").strip().rstrip("%") or 0)
        except ValueError:
            weight = 0.0
        holdings.append(Holding(ticker, name, weight))
    return holdings


def fetch_holdings(http: httpx.Client) -> list[Holding]:
    response = http.get(HOLDINGS_URL, timeout=30)
    response.raise_for_status()
    holdings = parse_holdings(response.text)
    if not holdings:
        raise RuntimeError("The SPUS holdings file had no companies in it.")
    return holdings


SUFFIX = re.compile(
    r"(\s*/The$|\s+Class [A-Z]$|,?\s+(Inc|Corp|Corporation|Co|Company|Ltd|Limited|plc|PLC|NV|SA|AG|LP|Holdings? Inc)\.?$)"
)


def short_name(name: str) -> str:
    """How the news names a company: "Apple", not "Apple Inc"."""
    previous = None
    while previous != name:
        previous, name = name, SUFFIX.sub("", name).strip()
    return name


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


def search_company(screener: Screener, holding: Holding, window: Window) -> list[SearchHit]:
    name = short_name(holding.name)
    seen: set[str] = set()
    hits: list[SearchHit] = []
    for query in QUERIES:
        for hit in screener.search(query.format(name=name), None, HITS_PER_QUERY, when=window):
            if hit.url and hit.url not in seen:
                seen.add(hit.url)
                hits.append(hit)
    return hits[:MAX_HITS]


# A result that never names Israel or a place the rules cover can't report a deal there: it isn't sent to the AI.
ISRAEL = re.compile(r"\b(israel\w*|idf|tel aviv|jerusalem|haifa|herzliya|west bank|golan|gaza|settlements?)\b", re.I)


def names_israel(hit: SearchHit) -> bool:
    return bool(ISRAEL.search(f"{hit.title} {hit.text} {hit.raw}"))


def excerpt(hit: SearchHit) -> str:
    """The search's own excerpt, which is about the query; the start of the page only when there is no excerpt."""
    text = hit.text if len(hit.text.strip()) >= 200 or not hit.raw else hit.raw
    return " ".join(text.split())[:HIT_CHARS]


def judge(screener: Screener, holding: Holding, hits: list[SearchHit], window: Window) -> list[dict[str, Any]]:
    """The deals the AI reads in the results, each checked: a real result, a known kind, a date inside the window."""
    results = "\n\n".join(
        f"[{n}] {hit.title}\n{hit.url}\nPublished: {hit.published[:10] or 'unknown'}\n{excerpt(hit)}"
        for n, hit in enumerate(hits, start=1)
    )
    name = short_name(holding.name)
    reply = screener.ask(PROMPT.format(name=name, ticker=holding.ticker, rules=rules(holding, window, CITE_NUMBER), results=results))
    try:
        return read_deals(reply, hits, window)
    except ValueError:
        return []


def rules(holding: Holding, window: Window, cite: str) -> str:
    return RULES.format(name=short_name(holding.name), start=window[0].isoformat(), end=window[1].isoformat(), cite=cite)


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


def read_deals(reply: str, hits: list[SearchHit], window: Window) -> list[dict[str, Any]]:
    deals = []
    for row in parse_rows(reply):
        kind, summary = str(row.get("kind", "")), str(row.get("summary", "")).strip()
        hit = cited(row, hits)
        if hit is None or kind not in KINDS or not summary:
            continue
        said = str(row.get("date", ""))
        day = find_date(said, hit.published)
        exactness = precision(said) if find_date(said, "") else "day"
        if day is None or not within(day, window, exactness):
            continue
        if exactness != "day" and not within(day, window):
            day = max(day, window[0])  # "2024" in a window from March 2024: shown as the window's start
        deals.append({"kind": kind, "deal_date": day, "summary": summary[:400], "url": hit.url, "title": hit.title[:200]})
    return deals


def find_deals(
    screener: Screener, holding: Holding, window: Window, should_stop: Callable[[], bool]
) -> tuple[list[dict[str, Any]], bool]:
    """The company's deals, and whether the fixed steps had to stand in for the deep agent."""
    research = getattr(screener, "research", None)  # screeners without a deep agent (tests, demo) use the fixed steps
    quick = (window[1] - window[0]).days <= QUICK_DAYS
    if callable(research) and not quick:
        try:
            task = f"Company: {short_name(holding.name)} (ticker {holding.ticker}). Dates: {window[0].isoformat()} to {window[1].isoformat()}."
            prompt = DEEP_PROMPT.format(searches=DEEP_SEARCHES, rules=rules(holding, window, CITE_URL))
            found = research(prompt, task, window, should_stop)
            return read_deals(found.reply, found.hits, window), False
        except (DailyLimitReached, StopRequested):
            raise
        except Exception:  # the model can't call tools, or never gave a valid answer
            pass
    hits = [hit for hit in search_company(screener, holding, window) if names_israel(hit)]
    return (judge(screener, holding, hits, window) if hits else []), callable(research) and not quick


def carry_over(session: Session, run: ScreenRun) -> set[str]:
    """Companies already checked by an earlier screen with the same dates: copied into this one, not checked again."""
    earlier = session.exec(
        select(ScreenRun.id).where(ScreenRun.id != run.id, ScreenRun.date_from == run.date_from, ScreenRun.date_to == run.date_to)
    ).all()
    if not earlier:
        return set()
    checks = session.exec(
        select(ScreenCheck).where(ScreenCheck.run_id.in_(earlier), ScreenCheck.status == "done").order_by(ScreenCheck.run_id.desc())
    ).all()
    latest: dict[str, ScreenCheck] = {}
    for check in checks:
        latest.setdefault(check.ticker, check)
    for ticker, check in latest.items():
        session.add(ScreenCheck(run_id=run.id, ticker=ticker, name=check.name, weight=check.weight, status="done"))
        for finding in session.exec(
            select(ScreenFinding).where(ScreenFinding.run_id == check.run_id, ScreenFinding.ticker == ticker)
        ).all():
            session.add(ScreenFinding(**{**finding.model_dump(exclude={"id", "run_id"}), "run_id": run.id}))
    session.commit()
    return set(latest)


def run_screen(
    session: Session,
    screener: Screener,
    run: ScreenRun,
    should_stop: Callable[[], bool] = lambda: False,
    on_progress: Callable[[ScreenRun], None] = lambda _run: None,
) -> ScreenRun:
    window: Window = (run.date_from, run.date_to)
    holdings = screener.holdings()
    known = carry_over(session, run)
    list_note = save_listings(session, screener, run, holdings)

    def check_of(holding: Holding, status: str = "done", error: str = "") -> ScreenCheck:
        return ScreenCheck(run_id=run.id, ticker=holding.ticker, name=holding.name, weight=holding.weight, status=status, error=error)

    def read(holding: Holding, ai: bool) -> Outcome:
        if ai:
            deals, fixed = find_deals(screener, holding, window, should_stop)
            outcome: Outcome = "fixed" if fixed else "read"
        else:  # no AI left today: keyword matching on the news results
            deals, outcome = keyword_deals(short_name(holding.name), search_company(screener, holding, window), window), "keywords"
        session.add(check_of(holding, "keywords" if outcome == "keywords" else "done"))
        for deal in deals:
            session.add(ScreenFinding(run_id=run.id, ticker=holding.ticker, company=holding.name, **deal))
        return outcome

    plan = Plan(
        steps=[Step(holding, holding.name) for holding in holdings if holding.ticker not in known],
        read=read,
        noun=Noun("company", "companies"),
        finder=screener,
        keyword_rule="only news results that name the company and a deal are kept, and their finds say so.",
        again="Run the screen again with the same dates to have the AI check them.",
        word="screen",
        notes=[list_note] if list_note else [],
        already_done=len([holding for holding in holdings if holding.ticker in known]),
        failed=lambda holding, error: session.add(check_of(holding, "failed", error)),
        after_step=on_progress,
    )
    return search_job.run(session, run, plan, should_stop)


class RealScreener:
    """The radar's own search chain and AI providers, plus the fund's holdings file."""

    def __init__(self, agent: Any, http: Optional[httpx.Client] = None):
        self.agent = agent
        self.http = http or httpx.Client(headers={"User-Agent": "IssueRadar/0.1"}, follow_redirects=True)
        self.notes: list[str] = agent.notes

    def holdings(self) -> list[Holding]:
        return fetch_holdings(self.http)

    def public_list(self) -> dict[str, Any]:
        response = self.http.get(LIST_URL, timeout=60)
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        return data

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


def build_screener(session: Session) -> RealScreener:
    from .agents.real import build_real_agent

    return RealScreener(build_real_agent(session))


class NoScreener:
    """Demo mode and tests that do not screen: no holdings, so a screen ends at once."""

    notes: list[str] = []

    def holdings(self) -> list[Holding]:
        return []

    def public_list(self) -> dict[str, Any]:
        return {}

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]:
        return []

    def ask(self, prompt: str) -> str:
        return "[]"
