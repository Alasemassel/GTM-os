"""The Starter Pack finder's organizations: who reaches the people the Hyko Starter Pack is for (independent experts,
freelance consultants, fractional executives, small consulting boutiques; gtm/ICP.md "Starter Pack fit"). Freelance and
independent-expert networks, professional associations and orders, founder and coworking communities, consulting
boutiques: places where a talk, a workshop or a member offer about the Starter Pack reaches many experts at once. The
people themselves come from the LinkedIn finder's Starter Pack topics (linkedin.py).

Organizations only, never people. For each chosen country, a few set searches (in French too where French is spoken),
then one AI call that lists the organizations the results name, how big or active each looks, a fit from 1 to 5 and the
organization's own general contact. Names, personal emails and phone numbers are never kept: an email is kept only when
it is a general one (contact@, bonjour@, info@...). The searches cost no AI. When every AI provider's daily limit is used
up, the search ends there and its note names the countries left, to search again later. Organizations are kept across
searches: one found again counts once more and keeps the status you gave it.

What is kept has to be usable (outreach_quality): one row per organization, a contact that is the organization's own (a
directory, a news article or a social post is only where it was found), a fit its reasons back up, and text without
mojibake.
"""

import re
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from sqlmodel import Session, select

from .agents.search import SearchHit
from .conferences import Finder
from .content import excerpt, openable
from .models import OutreachOrg, OutreachSearch, utcnow
from . import search_job
from .outreach_quality import best_contact, better_contact, checked_fit, city_from, fix_text, org_key
from .finder import cited, parse_rows
from .search_job import Noun, Outcome, Plan, Step

HITS_PER_QUERY = 8
AI_HITS = 40  # results the AI reads per country: those in the country and naming an organization first
# The board, in order: found, worth a try, written to, talking, a deal made. Not for us is set aside.
STATUSES = ("new", "interested", "contacted", "talking", "partner", "not_for_us")

# What kind of organization it is, read from the type the AI gave it: the first rule that matches wins.
TYPE_RULES: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    ("freelance", re.compile(r"freelanc|indépendant|independant|independent|portage|self-employed|collecti", re.I)),
    ("association", re.compile(r"associa|order|ordre|federation|fédération|chamber|chambre|cci|syndicat|institute|institut|club", re.I)),
    ("community", re.compile(r"communit|communauté|coworking|founder|entrepreneur|startup|incubat|accelerat|network|réseau|reseau", re.I)),
    ("boutique", re.compile(r"boutique|cabinet|consult|agency|agence|firm", re.I)),
)

# Why each one is worth reaching out to: what it has to do with the Starter Pack.
REASONS: dict[str, str] = {
    "freelance": "Its members are independent experts: the people the Starter Pack is for. A talk or member offer reaches many at once.",
    "association": "Its members are experts in one field: a workshop on building AI agents for their own work fits its events.",
    "community": "Founders and independents meet there: a session on teaching an AI agent your own task fits its programme.",
    "boutique": "A small expert team: the Starter Pack helps it build agents for its own work and its clients'.",
    "other": "It gathers experts ready to change how they work: the Starter Pack's audience.",
}


def field_of(kind: str, school: str) -> str:
    """What kind of organization it is: freelance, association, community, boutique or other."""
    return next((field for field, rule in TYPE_RULES if rule.search(school)), "other")


def reason_for(kind: str, school: str) -> str:
    """Why an organization is worth reaching out to, from what it is."""
    return REASONS[field_of(kind, school)]


@dataclass(frozen=True)
class Country:
    name: str  # in English
    local: str  # in its own language, for searches there ("" when it is the English name)
    tld: str  # its web domain ending
    french: bool = False  # searched in French too


# The countries the finder covers (gtm/ICP.md: France and the EU first, then the UK and the US). Germany and Austria are
# left out: gtm/RULES.md requires consent there even for B2B email, so their organizations couldn't be written to.
STATES: dict[str, Country] = {
    "FR": Country("France", "France", "fr", True),
    "BE": Country("Belgium", "Belgique", "be", True),
    "CH": Country("Switzerland", "Suisse", "ch", True),
    "LU": Country("Luxembourg", "Luxembourg", "lu", True),
    "GB": Country("United Kingdom", "", "uk"),
    "IE": Country("Ireland", "", "ie"),
    "NL": Country("Netherlands", "", "nl"),
    "ES": Country("Spain", "España", "es"),
    "IT": Country("Italy", "Italia", "it"),
    "PT": Country("Portugal", "", "pt"),
    "US": Country("United States", "", "us"),
    "CA": Country("Canada", "Canada", "ca", True),
}
# The countries a first search starts with.
DEFAULT_STATES = ("FR", "BE", "CH", "LU", "GB", "US")

PROMPT = """You help Hyko.ai, a no-code AI agent builder, find {what} in {state} to reach out to. {goal}

Below are web search results. List each {one} in {state} that a result names.
{rules}
Leave out anything outside {state}, anything that is not {a_one}, and repeats.
Never give a person's name, a personal email or a phone number.

Answer with only a JSON array, one item per {one}, no other text. Each item: {{"n": the number of the result that names
it, "name": its name as the result gives it, "school": {school}, "city": the city it is based in or "", "state": "{state}",
"size": what the result says about how big or active it is (members, followers, events, programs), or "" when it
says nothing, "fit": a whole number from 1 to 5, {fit}, "why": one plain sentence on the fit that names what its page
shows (members, events, who it gathers), "contact": the {one}'s own general email or the url of its own website or
contact page when the result gives one, else "". A directory, a map, a news article or a social media post is not its
contact.}}.
In "why", say "its page" or "its website", never "the result" or a result's number: the reader never sees the results.
Answer [] when no result names one. Results may be in French: answer in English.

{results}"""


@dataclass(frozen=True)
class Kind:
    key: str
    one: str  # "organization"
    many: str  # "organizations"
    what: str  # for the prompt
    goal: str
    rules: str
    school: str  # what the "school" field holds: here, the organization's type
    fit: str
    queries: tuple[str, ...]  # {state} is the country's name in English
    names: "re.Pattern[str]"  # what a result must name: those results are read first
    french_queries: tuple[str, ...] = ()  # {state} is the country's own name; for French-speaking countries


KINDS: dict[str, Kind] = {
    kind.key: kind
    for kind in (
        Kind(
            key="starter",
            one="organization",
            many="organizations",
            what="organizations that gather independent experts and small expert firms (freelance and independent-expert "
                 "networks, professional associations and orders, founder and coworking communities, consulting boutiques)",
            goal="The aim is to present the Hyko Starter Pack, a 6-month guided cohort where experts build their own AI "
                 "agents without code, through a talk, a workshop or a member offer, so large, active organizations of "
                 "independent experts matter most.",
            rules="Only member organizations, networks, collectives, communities and small consulting firms whose members "
                  "or partners are independent professionals or experts. Not large companies, not job boards, not "
                  "directories, not software vendors.",
            school="its type in a few words (\"freelance network\", \"professional association\", \"founder community\", \"consulting boutique\")",
            fit="5 for a large, active organization of independent experts with regular events, 1 when the result shows little",
            queries=(
                "freelance consultants network {state}",
                "independent professionals association {state}",
                "fractional executives network {state}",
                "independent consultants community {state} events",
                "freelancers collective {state} members",
                "consulting boutiques association {state}",
                "founders community {state} AI workshop",
                "professional association {state} artificial intelligence members",
            ),
            names=re.compile(r"\b(association|network|collective|community|club|chamber|federation|society|institute|"
                             r"guild|alliance|council|order|réseau|collectif|communauté|fédération|chambre|ordre|cabinet|"
                             r"boutique|freelance|indépendants?)\b", re.I),
            french_queries=(
                "réseau de consultants indépendants {state}",
                "association de freelances {state}",
                "collectif d'indépendants {state} membres",
                "dirigeants à temps partagé réseau {state}",
                "communauté d'entrepreneurs {state} intelligence artificielle atelier",
                "cabinet de conseil indépendant {state} réseau",
            ),
        ),
    )
}


def queries_for(kind: Kind, state: str) -> list[str]:
    country = STATES[state]
    queries = [query.format(state=country.name) for query in kind.queries]
    if country.french:
        queries += [query.format(state=country.local or country.name) for query in kind.french_queries]
    return queries


def search_state(finder: Finder, kind: Kind, state: str) -> list[SearchHit]:
    """Every search's results, each url once. One search failing skips it; only when every search fails does the state fail."""
    seen: set[str] = set()
    hits: list[SearchHit] = []
    failed: Optional[Exception] = None
    # An organization's own page is not news: the search tools' default "last year" filter would hide most of them
    # (a chapter's homepage), so the finders search all time.
    chain = getattr(getattr(finder, "agent", None), "search", None)
    if hasattr(chain, "set_lookback"):
        chain.set_lookback(None)
    for query in queries_for(kind, state):
        try:
            found = finder.search(query, None, HITS_PER_QUERY)
        except Exception as error:
            failed = error
            continue
        for hit in found:
            if openable(hit.url) and hit.url not in seen:
                seen.add(hit.url)
                hits.append(hit)
    if failed is not None and not hits:
        raise failed
    return hits


def clean(text: Any, limit: int) -> str:
    return fix_text(str(text or ""))[:limit]


RESULT_WORDS = [
    (re.compile(r"\b[Rr]esults \[?\d+\]?(?: ?(?:and|,|&) ?\[?\d+\]?)+"), "its pages"),
    (re.compile(r"\b[Rr]esult ?\[?\d+\]?"), "its page"),
    (re.compile(r"\b(?:the|this|that) (?:search )?result\b", re.I), "its page"),
    (re.compile(r"\b(?:the|other) (?:search )?results\b", re.I), "its pages"),
    (re.compile(r"\b(?:a separate|another) result\b", re.I), "another page"),
    (re.compile(r"(^|(?<=[.!?] ))Result\b"), "Its page"),
]


def plain_why(text: str) -> str:
    """The model's "why" without its view of the search ("the result", "Result 14"), which the reader never sees."""
    for pattern, words in RESULT_WORDS:
        text = pattern.sub(words, text)
    return re.sub(r"(^|[.!?] )(its|another) page", lambda m: m.group(1) + m.group(2).capitalize() + " page", text)


def in_state(hit: SearchHit, state: str) -> bool:
    """A result that names the country (in English or its own language) or is on its web domain."""
    country = STATES[state]
    text = f"{hit.title} {hit.text}"
    names = [name for name in (country.name, country.local) if name]
    host = (urlsplit(hit.url).hostname or "").lower()
    return any(re.search(rf"\b{re.escape(name)}\b", text, re.I) for name in names) or host.endswith("." + country.tld)


def same_state(said: str, state: str) -> bool:
    said = said.strip().lower()
    country = STATES[state]
    return not said or said in (state.lower(), country.name.lower(), country.local.lower())


def read_orgs(finder: Finder, kind: Kind, state: str, hits: list[SearchHit]) -> list[dict[str, Any]]:
    """The organizations the AI reads in the results, each tied to a result it really saw."""
    # The country's own results first: a semantic search often answers a query naming a country with pages from others.
    hits = sorted(hits, key=lambda hit: (not in_state(hit, state), not kind.names.search(f"{hit.title} {hit.text}")))[:AI_HITS]
    results = "\n\n".join(f"[{n}] {hit.title}\n{hit.url}\n{excerpt(hit)}" for n, hit in enumerate(hits, start=1))
    reply = finder.ask(
        PROMPT.format(
            what=kind.what, state=STATES[state].name, goal=kind.goal, one=kind.one, a_one=f"a{'n' if kind.one[0].lower() in 'aeiou' else ''} {kind.one}",
            rules=kind.rules, school=kind.school, fit=kind.fit, results=results,
        )
    )
    try:
        rows = parse_rows(reply)
    except ValueError:
        return []
    kept = [(row, hit) for row in rows if (hit := cited(row, hits)) is not None]
    cites: dict[str, int] = {}
    for _row, hit in kept:
        cites[hit.url] = cites.get(hit.url, 0) + 1
    found = []
    for row, hit in kept:
        name = clean(row.get("name"), 200)
        if len(name) < 3 or not same_state(str(row.get("state", "")), state):
            continue
        fit, school, size, why = row.get("fit"), clean(row.get("school"), 200), clean(row.get("size"), 300), plain_why(clean(row.get("why"), 300))
        fit = min(max(fit, 1), 5) if isinstance(fit, int) else 0
        # the result's page is the organization's own only when it names this organization alone
        contact = best_contact(clean(row.get("contact"), 300), hit.url, cites[hit.url] == 1)
        found.append({
            "name": name, "school": school, "city": clean(row.get("city"), 100) or city_from(state, name, hit.title), "size": size,
            "fit": checked_fit(kind.key, fit, why, size, school), "why": why, "contact": contact, "hit": hit,
        })
    return found


def save_org(session: Session, search: OutreachSearch, state: str, found: dict[str, Any], seen: set[int]) -> None:
    """Keeps one organization: new, or found again under the same key. One too vague to reach (no name words, no
    website of its own) is not kept."""
    hit: SearchHit = found["hit"]
    key = org_key(search.kind, state, found["name"], found["school"], found["contact"])
    if key is None:
        return
    org = session.exec(select(OutreachOrg).where(OutreachOrg.key == key)).first()
    if org is None:
        org = OutreachOrg(
            kind=search.kind, key=key, name=found["name"], school=found["school"], city=found["city"], state=state, size=found["size"],
            fit=found["fit"], why=found["why"], contact=found["contact"], url=hit.url, source_title=clean(hit.title, 200), search_id=search.id,
        )
    else:
        if org.id not in seen:
            org.seen += 1
            org.last_seen_at = utcnow()
        if found["fit"] > org.fit:  # a better-read source wins
            org.fit, org.why, org.size = found["fit"], found["why"] or org.why, found["size"] or org.size
        org.school, org.city = org.school or found["school"], org.city or found["city"]
        org.size = org.size or found["size"]
        org.contact = better_contact(org.contact, found["contact"])
        org.name, org.city = fix_text(org.name), fix_text(org.city)
        org.fit = checked_fit(org.kind, org.fit, org.why, org.size, org.school)
    session.add(org)
    session.commit()
    session.refresh(org)
    if org.id is not None:
        seen.add(org.id)


def run_outreach_search(
    session: Session, finder: Finder, search: OutreachSearch, should_stop: Callable[[], bool] = lambda: False
) -> OutreachSearch:
    kind = KINDS[search.kind]
    seen: set[int] = set()

    def read(state: str, _ai: bool) -> Outcome:  # no keyword rules: without the AI, the states left wait
        hits = search_state(finder, kind, state)
        for found in read_orgs(finder, kind, state, hits) if hits else []:
            save_org(session, search, state, found, seen)
        return "read"

    steps = [Step(state, STATES[state].name) for state in search.states.split(",") if state in STATES]
    return search_job.run(session, search, Plan(steps=steps, read=read, noun=Noun("country", "countries"), finder=finder), should_stop)
