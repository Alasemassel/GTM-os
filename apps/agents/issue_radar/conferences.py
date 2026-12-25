"""The events finder: business events in France, elsewhere in Europe, the UK and the US about AI agents, automation,
no-code and AI in the enterprise, where Hyko's team can meet its audiences (gtm/ICP.md).

For each chosen country a deep agent (github.com/langchain-ai/deepagents) plans its own web searches (Firecrawl, then
Tavily, then DuckDuckGo) and opens the pages of events whose dates the results don't give. When the model can't run the
agent, that country gets the fixed steps instead: eight set searches a year, then one AI call over the results. An event is kept when it is in one of the chosen countries and starts between
the chosen dates. Once every AI provider's daily limit is used up, the remaining countries still get the fixed searches,
and keyword rules read the results instead of the AI (see no_ai.py). Events are kept across searches, so the events board keeps each one where you put it.
"""

import re
from dataclasses import replace
from datetime import date
from typing import Any, Callable, Optional, Protocol
from urllib.parse import urlsplit

from sqlmodel import Session, select

from .agents.deep import page_to_text
from .agents.retry import DailyLimitReached, StopRequested
from .agents.search import SearchHit, Window
from .models import Conference, ConferenceFind, ConferenceSearch
from .no_ai import EVENT, TOPIC, keyword_events
from .finder import cited, parse_rows, find_date, precision, within
from . import search_job
from .search_job import Noun, Outcome, Plan, Step

COUNTRIES = ("France", "United Kingdom", "Germany", "Netherlands", "Belgium", "Spain", "Switzerland", "United States")
STAGES = ("found", "interested", "going", "went", "not_for_us")
TOPICS = (
    "AI conference",
    "generative AI summit",
    "AI agents conference",
    "automation and AI expo",
    "no-code conference",
    "enterprise AI forum",
    "CIO summit AI",
    "AI startup event",
)
# The main city goes into every other search: "AI agents conference Paris France 2027" finds what the country alone misses.
CITIES = {
    "France": "Paris", "United Kingdom": "London", "Germany": "Berlin", "Netherlands": "Amsterdam", "Belgium": "Brussels",
    "Spain": "Barcelona", "Switzerland": "Zurich", "United States": "",
}
EXACTNESS = {"year": 0, "month": 1, "day": 2}  # a better-known date replaces a vaguer one
HITS_PER_QUERY = 8
MAX_HITS = 60  # the keyword rules read them all
AI_HITS = 25  # the AI reads the most promising ones: a longer prompt overflows the smaller models
PAGE_READS = 10  # undated results without page text: their pages are opened to find the date, at most this many
MIN_DAYS = 90  # a year with less of it inside the window isn't searched: late in a year, its results are past editions
HIT_CHARS = 1200
# Listing sites for paper-mill "International Conference on ..." events: many results, none of them real summits.
SKIP_DOMAINS = (
    "conferenceindex.org", "waset.org", "conferencealert", "allconferencealert.", "internationalconferencealerts.",
    "conferenceinusa.", "conferenceineurope.", "academicsconference.", "researchconference.",
)

PROMPT = """You find business events for Hyko.ai, a no-code AI agent builder. Below are web search results about events in {country}.

{rules}

{results}"""

RULES = """List each conference, summit, forum, expo or startup event in them that is about one of: AI or generative AI in
business, AI agents, automation or no-code, AI for CIOs and IT leaders, or AI startups and founders.
Leave out academic paper conferences, courses, webinars that are online only, events outside {country}, and editions
that already took place. Only events starting between {start} and {end}. Use only the date the result gives; never
guess one. When a result announces an upcoming edition but gives only its year, give "YYYY".

Answer with only a JSON array, one item per event, no other text. Each item: {{{cite}, "name": the event's name without its year, "start": "YYYY-MM-DD", or "YYYY-MM" or "YYYY" when that is all the result gives,
"end": "YYYY-MM-DD" or "", "city": the city, "country": "{country}", "topic": a few words, "summary": one plain sentence
on who it is for and what happens there}}. Answer [] when no result announces such an event.

Country: {country}"""

CITE_NUMBER = '"n": the number of the result that announces it'
CITE_URL = '"url": the url of the search result or page that announces it, copied exactly'

DEEP_PROMPT = """You find upcoming business events in one country for Hyko.ai, a no-code AI agent builder. Use the
search_web tool: plan up to {searches} searches, for example "AI conference", "generative AI summit", "AI agents
conference", "automation and AI expo", "no-code conference" or "CIO summit AI" with the country or its main city and
the year of the events you are looking for. Results about editions already past are common: search for
the next edition. When a result names a promising
event but not when its next edition takes place, open its page with read_page (up to {reads} pages) to find the date.

{rules}

Never invent an event, a date or a url: every item must come from a search result or a page you opened."""
DEEP_SEARCHES = 10
DEEP_READS = 6


class Finder(Protocol):
    notes: list[str]

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]: ...

    def ask(self, prompt: str) -> str: ...


def search_years(window: Window) -> list[int]:
    """The years worth putting in a search: those with at least MIN_DAYS inside the window, or the last one."""
    years = [
        year for year in range(window[0].year, window[1].year + 1)
        if (min(window[1], date(year, 12, 31)) - max(window[0], date(year, 1, 1))).days + 1 >= MIN_DAYS
    ]
    return (years or [window[1].year])[:2]


def queries_for(country: str, window: Window) -> list[str]:
    city = CITIES.get(country, "")
    return [
        " ".join(part for part in (topic, city if n % 2 else "", country, str(year)) if part)
        for year in search_years(window) for n, topic in enumerate(TOPICS)
    ]


def event_key(name: str, start: date) -> str:
    """The same event under slightly different names: "AI Agents Summit" and "the 3rd AI Agents Summit 2027"."""
    name = re.sub(r"\b(19|20)\d{2}\b|\b\d+(st|nd|rd|th)\b|\b(the|annual|edition)\b", " ", name.lower())
    return f"{re.sub(r'[^a-z0-9]', '', name)}-{start.year}"


# Words every event name shares: they say nothing about which event it is.
GENERIC = frozenset({"the", "and", "of", "on", "for", "in", "a", "an", "at", "international", "conference", "annual", "edition"})


def words(name: str, place: tuple[str, ...] = ()) -> set[str]:
    """An event name's telling words: no years, no ordinals, no city or country ("AI Expo, Paris, France")."""
    plain = re.sub(r"\b(19|20)\d{2}\b|\b\d+(st|nd|rd|th)\b|'s\b", " ", name.lower())
    found = set(re.findall(r"[a-z0-9]+", plain)) - GENERIC
    return found - {word for part in place for word in re.findall(r"[a-z0-9]+", part.lower())}


def site(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def page(url: str) -> str:
    parts = urlsplit(url)
    return f"{site(url)}{parts.path.rstrip('/')}"


def elsewhere(city: str, other: str) -> bool:
    """Both places known, and different."""
    return bool(city and other and city.strip().lower() != other.strip().lower())


def same_event(one: Conference, other: Conference) -> bool:
    """Two finds of one event under different names. Same country, and either the same page and start date, or one
    name's telling words all in the other's with the same city and day, or on the same website in the same year.
    "AI Expo" and "AI Expo & Conference" in Paris on March 29 are one event; two different conferences that a
    listing site puts on the same day are not."""
    if one.country != other.country or elsewhere(one.city, other.city):
        return False
    if page(one.url) == page(other.url) and one.start_date == other.start_date:
        return True
    place = (one.city, one.country, other.city, other.country)
    mine, theirs = words(one.name, place), words(other.name, place)
    if not mine or not theirs or not (mine <= theirs or theirs <= mine):
        return False
    same_day = one.date_known == other.date_known == "day" and one.start_date == other.start_date and one.city.lower() == other.city.lower()
    same_site = site(one.url) == site(other.url) and one.start_date.year == other.start_date.year
    return same_day or same_site


def search_country(finder: Finder, country: str, window: Window) -> list[SearchHit]:
    """Every search's results, each url once. One search failing (DuckDuckGo finding nothing, most often) skips it; only
    when every search fails does the country fail."""
    seen: set[str] = set()
    hits: list[SearchHit] = []
    queries = queries_for(country, window)
    failed: Optional[Exception] = None
    for query in queries:
        try:
            found = finder.search(query, None, HITS_PER_QUERY)
        except Exception as error:
            failed = error
            continue
        for hit in found:
            if hit.url and hit.url not in seen and not any(domain in hit.url for domain in SKIP_DOMAINS):
                seen.add(hit.url)
                hits.append(hit)
    if failed is not None and not hits:
        raise failed
    return hits[:MAX_HITS]


def promising(hit: SearchHit) -> int:
    """How much a result looks like an event of ours: an event in its title, then the topic in its title or text."""
    return 2 * bool(EVENT.search(hit.title)) + bool(TOPIC.search(hit.title)) + bool(TOPIC.search(hit.text))


def with_pages(finder: Finder, hits: list[SearchHit]) -> list[SearchHit]:
    """Opens the pages of promising results that came without page text (DuckDuckGo gives none), so their dates can be read."""
    http = getattr(finder, "http", None)
    if http is None:
        return hits
    reads, read = 0, []
    for hit in hits:
        if reads < PAGE_READS and len(hit.raw) < 500 and EVENT.search(hit.title) and TOPIC.search(f"{hit.title} {hit.text}"):
            reads += 1
            try:
                response = http.get(hit.url, timeout=20)
                response.raise_for_status()
                hit = replace(hit, raw=page_to_text(response.text)[:12000])
            except Exception:  # a page that won't open keeps its snippet
                pass
        read.append(hit)
    return read


def page_text(hit: SearchHit) -> str:
    """The search's excerpt, then the start of the page, where an event page puts its dates and venue."""
    text = " ".join(hit.text.split())
    raw = " ".join(hit.raw.split())
    if raw and raw[:200] not in text:
        text = f"{text} … {raw}"
    return text[:HIT_CHARS]


def rules(country: str, window: Window, cite: str) -> str:
    return RULES.format(country=country, start=window[0].isoformat(), end=window[1].isoformat(), cite=cite)


def read_events(finder: Finder, country: str, hits: list[SearchHit], window: Window) -> list[dict[str, Any]]:
    hits = sorted(hits, key=promising, reverse=True)[:AI_HITS]
    results = "\n\n".join(
        f"[{n}] {hit.title}\n{hit.url}\n{page_text(hit)}" for n, hit in enumerate(hits, start=1)
    )
    reply = finder.ask(PROMPT.format(country=country, rules=rules(country, window, CITE_NUMBER), results=results))
    try:
        return events_in(reply, country, hits, window)
    except ValueError:
        return []


def event_name(said: str, country: str) -> tuple[str, str]:
    """An event's name tidied, and the city when the model tucked the place onto the name:
    "International AI Expo , Paris, France" -> ("International AI Expo", "Paris")."""
    name = re.sub(r"\s+([,.;:!?])", r"\1", " ".join(said.split()))
    parts = [part.strip() for part in name.split(",")]
    if len(parts) >= 2 and parts[-1].lower() == country.lower():
        city = parts[-2] if len(parts) >= 3 and place_like(parts[-2]) else ""
        return ", ".join(parts[: len(parts) - (2 if city else 1)]), city
    return name, ""


# Words an event's name has and a city's doesn't: "Finance, Technology and Investment Summit" is all name.
EVENT_WORDS = re.compile(r"\b(summit|expo|conference|forum|congress|week|festival|fair|show|convention|symposium|meeting|"
                         r"ai|artificial|intelligence|automation|agents?|no-?code|data|cloud|digital|technology|tech|startups?|and)\b|&", re.IGNORECASE)


def place_like(part: str) -> bool:
    return 0 < len(part.split()) <= 3 and not EVENT_WORDS.search(part)


def events_in(reply: str, country: str, hits: list[SearchHit], window: Window) -> list[dict[str, Any]]:
    """The events a reply lists, each checked: a real result, the right country, a start inside the window."""
    events = []
    for row in parse_rows(reply):
        name, tucked_city = event_name(str(row.get("name", "")), country)
        hit = cited(row, hits)
        if hit is None or not name or str(row.get("country", "")).strip() != country:
            continue
        said = str(row.get("start", ""))
        start = find_date(said, "")
        known = precision(said)
        if start is None or not within(start, window, known):
            continue
        if known == "year" and start.year == window[0].year and window[0].month > 6:
            continue  # "2026" in a window from December 2026: most likely an edition already past
        end = find_date(str(row.get("end", "")), "")
        events.append({
            "name": name[:200], "start_date": start, "end_date": end if end and end >= start else None,
            "date_known": known, "date_exact": known == "day", "city": (str(row.get("city", "")).strip() or tucked_city)[:100], "country": country,
            "topic": str(row.get("topic", "")).strip()[:100], "summary": str(row.get("summary", "")).strip()[:400], "url": hit.url,
        })
    return events


def find_events(finder: Finder, country: str, window: Window, should_stop: Callable[[], bool]) -> tuple[list[dict[str, Any]], bool]:
    """The country's events, and whether the fixed steps had to stand in for the deep agent."""
    research = getattr(finder, "research", None)  # finders without a deep agent (tests, demo) use the fixed steps
    if callable(research):
        try:
            task = f"Country: {country}. Events starting between {window[0].isoformat()} and {window[1].isoformat()}."
            prompt = DEEP_PROMPT.format(searches=DEEP_SEARCHES, reads=DEEP_READS, rules=rules(country, window, CITE_URL))
            # No date filter on the searches: announcements of future events are often published long before.
            found = research(prompt, task, None, should_stop, max_searches=DEEP_SEARCHES, max_reads=DEEP_READS, skip=SKIP_DOMAINS)
            return events_in(found.reply, country, found.hits, window), False
        except (DailyLimitReached, StopRequested):
            raise
        except Exception:  # the model can't call tools, or never gave a valid answer
            pass
    hits = search_country(finder, country, window)
    return (read_events(finder, country, hits, window) if hits else []), callable(research)


def save_event(session: Session, search: ConferenceSearch, found: dict[str, Any], seen: set[int]) -> None:
    """New events start in Found; an event found again keeps its lane, and an exact date replaces a month."""
    def by_key(key: str) -> tuple[str, Optional[Conference]]:
        """The event under this key, or under the key with the country added when the one there is in another
        country: "AI Expo" in France and in Germany are two events, even with no city given."""
        event = session.exec(select(Conference).where(Conference.key == key)).first()
        if event is not None and event.country != found["country"]:
            key = f"{key}-{re.sub(r'[^a-z0-9]', '', found['country'].lower())}"
            event = session.exec(select(Conference).where(Conference.key == key)).first()
        return key, event

    key, event = by_key(event_key(found["name"], found["start_date"]))
    if event is not None and elsewhere(event.city, found["city"]):
        # One name, another city: a different edition, like a summit held in Paris in March and Lyon in May.
        key, event = by_key(f"{key}-{re.sub(r'[^a-z0-9]', '', found['city'].lower())}")
    if event is None:
        candidate = Conference(key=key, **found)
        neighbours = session.exec(select(Conference).where(Conference.country == candidate.country)).all()
        event = next((one for one in neighbours if same_event(one, candidate)), None)
    if event is None:
        event = Conference(key=key, **found)
    elif EXACTNESS[found["date_known"]] > EXACTNESS[event.date_known]:
        event.start_date, event.end_date = found["start_date"], found["end_date"]
        event.date_known, event.date_exact = found["date_known"], found["date_exact"]
    session.add(event)
    session.commit()
    session.refresh(event)
    if event.id is not None and event.id not in seen:
        seen.add(event.id)
        session.add(ConferenceFind(search_id=search.id, conference_id=event.id))
        session.commit()


def run_search(
    session: Session,
    finder: Finder,
    search: ConferenceSearch,
    should_stop: Callable[[], bool] = lambda: False,
) -> ConferenceSearch:
    window: Window = (search.date_from, search.date_to)
    seen: set[int] = set()

    def read(country: str, ai: bool) -> Outcome:
        if ai:
            events, fixed = find_events(finder, country, window, should_stop)
            outcome: Outcome = "fixed" if fixed else "read"
        else:  # no AI left today: the searches need none, keyword rules read them
            events, outcome = keyword_events(country, with_pages(finder, search_country(finder, country, window)), window), "keywords"
        # Several results about one event: the one with the exact date goes last, so it wins.
        for found in sorted(events, key=lambda event: EXACTNESS[event["date_known"]]):
            save_event(session, search, found, seen)
        return outcome

    plan = Plan(
        steps=[Step(country, country) for country in search.countries.split(",") if country],
        read=read,
        noun=Noun("country", "countries"),
        finder=finder,
        keyword_rule="only results that name an event, a topic and a start date are kept, and they say so.",
    )
    return search_job.run(session, search, plan, should_stop)


def merge_duplicates(session: Session, apply: bool = False) -> list[tuple[str, str]]:
    """Events saved twice under different names, as (kept, merged) names. With `apply`, each duplicate's search finds
    move to the event kept and the duplicate is removed. The one kept is the one you already placed on the board, else
    the one with the best-known date, else the first found."""
    events = sorted(session.exec(select(Conference)).all(), key=lambda one: (one.stage == "found", -EXACTNESS[one.date_known], one.id or 0))
    kept: list[Conference] = []
    merged: list[tuple[str, str]] = []
    for event in events:
        twin = next((one for one in kept if same_event(one, event)), None)
        if twin is None:
            kept.append(event)
            continue
        merged.append((twin.name, event.name))
        if apply:
            for find in session.exec(select(ConferenceFind).where(ConferenceFind.conference_id == event.id)).all():
                find.conference_id = twin.id or 0
                session.add(find)
            session.delete(event)
    if apply:
        session.commit()
    return merged
