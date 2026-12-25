"""Agents 5, 6 and 7: outreach lists. Agent 5 finds Muslim Student Associations (MSAs) with many members, for workshops
with students about to start their first job. Agent 6 finds mosques with younger congregations: youth and young
professional programs, college students, a university nearby. Agent 7 finds Muslim professional associations (lawyers,
doctors, business owners) to partner with.

Both look at organizations, never at people. For each chosen US state, a few set searches, then one AI call that lists
the organizations the results name, how big or active each looks, a fit from 1 to 5 and the organization's own general
contact. Names, personal emails and phone numbers are never kept: an email is kept only when it is a general one
(info@, msa@, contact@...). The searches cost no AI. When every AI provider's daily limit is used up, the search ends
there and its note names the states left, to search again later: keyword rules guessed too often (another state's MSA,
a name with no school), so a list to reach out from keeps only what the AI read. Organizations are kept across
searches: one found again counts once more and keeps the status you gave it.

What is kept has to be usable (outreach_quality): one row per organization (an MSA is its school), a contact that is the
organization's own (a directory, a news article or a social post is only where it was found), a fit its reasons back up,
and text without mojibake. An MSA that names no school and has no website of its own is too vague to reach: not kept.
"""

import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

from sqlmodel import Session, select

from .agents.search import SearchHit
from .conferences import Finder
from .content import excerpt, openable
from .models import OutreachOrg, OutreachSearch, utcnow
from . import search_job
from .outreach_quality import best_contact, better_contact, checked_fit, city_from, fix_text, legacy_key, org_key
from .screen import cited, parse_rows
from .search_job import Noun, Outcome, Plan, Step

HITS_PER_QUERY = 8
AI_HITS = 40  # results the AI reads per state: those that name an MSA or a mosque first
# The outreach board, in order: found, worth a try, written to, talking, a deal made. Not for us is set aside.
STATUSES = ("new", "interested", "contacted", "talking", "partner", "not_for_us")

# What a network's members do, read from the field the AI gave it: the first rule that matches wins.
FIELD_RULES: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    ("several", re.compile(r",|\b(multiple|several|various|all) (professions|fields)\b", re.I)),
    ("law", re.compile(r"\b(law|legal|lawyers?|attorneys?|bar)\b", re.I)),
    ("health", re.compile(r"medic|health|physician|doctor|nurs|dent|pharm", re.I)),
    ("business", re.compile(r"business|entrepreneur|chamber|founder|commerce", re.I)),
    ("tech", re.compile(r"engineer|tech|software|computer|\bit\b", re.I)),
    ("finance", re.compile(r"financ|account|bank|invest", re.I)),
)

# Why each one is worth reaching out to: what it has to do with a 401(k).
REASONS: dict[str, str] = {
    "msa": "Students about to start their first job will pick a 401(k) for the first time: a workshop reaches them before they choose.",
    "mosque": "Young professionals in the congregation are starting 401(k)s and changing jobs: a talk on halal retirement savings and rollovers fits.",
    "law": "Lawyers earn well and move between firms, leaving 401(k)s behind: a member talk on halal 401(k)s and rollovers fits a bar's events.",
    "health": "Doctors and nurses earn well and change employers often (residency, new hospitals), so halal 401(k)s and rollovers are a real need.",
    "business": "Business owners pick the retirement plan for themselves and their staff: a halal 401(k) or Solo 401(k) is a direct fit.",
    "several": "Members span several professions, so one talk on halal 401(k)s and rollovers reaches many employees and employers at once.",
    "tech": "Engineers and tech workers change jobs often and leave 401(k)s behind: rollovers into halal investments are a clear need.",
    "finance": "Finance professionals know 401(k)s well and can pass a halal option on to clients and colleagues.",
    "other": "Working professionals with a 401(k): a member talk or newsletter piece on halal retirement savings and rollovers fits.",
}


def field_of(kind: str, school: str) -> str:
    """What a network's members do: law, health, business, tech, finance, several or other. Only networks have one."""
    if kind != "network":
        return ""
    return next((field for field, rule in FIELD_RULES if rule.search(school)), "other")


def reason_for(kind: str, school: str) -> str:
    """Why an organization is worth reaching out to, from what it is."""
    return REASONS[field_of(kind, school) or kind]

STATES: dict[str, str] = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii",
    "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
# The states a first search starts with: those with the most Muslims in the US.
DEFAULT_STATES = ("CA", "NY", "TX", "IL", "NJ", "MI", "FL", "VA", "PA", "OH", "GA", "MD")

PROMPT = """You help Wasat, a halal investing app in the US, find {what} in {state} to reach out to. {goal}

Below are web search results. List each {one} in {state} that a result names.
{rules}
Leave out anything outside {state}, anything that is not {a_one}, and repeats.
Never give a person's name, a personal email or a phone number.

Answer with only a JSON array, one item per {one}, no other text. Each item: {{"n": the number of the result that names
it, "name": its name as the result gives it, "school": {school}, "city": the city it is in (for a school, the city of its campus) or "", "state": "{state}",
"size": what the result says about how big or active it is (members, followers, attendance, programs), or "" when it
says nothing, "fit": a whole number from 1 to 5, {fit}, "why": one plain sentence on the fit that names what its page
shows (members, youth, college or young professional programs, a university), "contact": the {one}'s own general email or
the url of its own website or contact page when the result gives one, else "". A directory, a map, a news article or a
social media post is not its contact.}}.
In "why", say "its page" or "its website", never "the result" or a result's number: the reader never sees the results.
Answer [] when no result names one.

{results}"""


@dataclass(frozen=True)
class Kind:
    key: str
    one: str  # "MSA"
    many: str  # "MSAs"
    what: str  # for the prompt
    goal: str
    rules: str
    school: str
    fit: str
    queries: tuple[str, ...]  # {state} is the state's name
    names: "re.Pattern[str]"  # what a result must name: those results are read first


KINDS: dict[str, Kind] = {
    kind.key: kind
    for kind in (
        Kind(
            key="msa",
            one="MSA",
            many="MSAs",
            what="Muslim Student Associations (MSAs) at universities and colleges",
            goal="The aim is workshops on halal investing and a first 401k for students about to start their first job, so large, active chapters matter most.",
            rules="Only Muslim Student Associations (or Muslim student groups with another name) at a university or college.",
            school="the university or college",
            fit="5 for a large, active chapter at a big university, 1 when the result shows little",
            queries=(
                "Muslim Student Association {state} university",
                "MSA Muslim Students Association {state} college",
                "Muslim Student Association {state} members events",
                "MSA {state} university jummah iftar",
                "Muslim Student Association {state} instagram",
                "MSA {state} campus organization directory Muslim",
                "largest Muslim Student Association {state}",
                "Muslim Students Association {state} community college",
            ),
            names=re.compile(r"\bMSA\b|muslim students?'? association|muslim student (union|organi[sz]ation|society)", re.I),
        ),
        Kind(
            key="mosque",
            one="mosque",
            many="mosques",
            what="mosques and Islamic centers with young congregations",
            goal="The aim is talks on halal investing and a first 401k for young adults and young professionals, so mosques with many young people matter most.",
            rules="Only mosques, masjids and Islamic centers. Signs of a young congregation: youth or young professional programs, college students, a university nearby.",
            school="a university the result says is nearby, or \"\"",
            fit="5 for a mosque with active young professional or college programs, 1 when the result shows nothing about young people",
            queries=(
                "mosque young professionals program {state}",
                "Islamic center youth program {state}",
                "masjid college students {state}",
                "Islamic center near university {state} Muslim students",
                "Muslim young professionals network {state} masjid",
                "mosque youth group {state} halaqa",
                "Islamic center {state} college students programs",
                "masjid {state} young adults program",
            ),
            names=re.compile(r"\b(mosque|masjid|islamic (center|centre|society|association|community))\b", re.I),
        ),
        Kind(
            key="network",
            one="network",
            many="networks",
            what="Muslim professional associations and networks (lawyers, doctors and health workers, business owners, engineers, tech and finance professionals)",
            goal="The aim is partnerships: a talk or webinar for members, a member benefit or a newsletter mention on halal investing and retirement, so large, active associations of well-paid professionals matter most.",
            rules="Only associations, networks, chambers of commerce, bar associations, medical societies and similar member groups for Muslim professionals or business owners, including the state chapter of a national one. Not mosques, student groups, single companies or law firms.",
            school="the profession or field it serves, in a few words (\"law\", \"medicine\", \"business owners\", \"engineering\")",
            fit="5 for a large, active association of well-paid professionals with regular events, 1 when the result shows little",
            queries=(
                "Muslim bar association {state}",
                "Muslim lawyers association {state}",
                "Muslim doctors physicians association {state} chapter",
                "Islamic Medical Association {state} chapter",
                "Muslim chamber of commerce {state}",
                "Muslim business owners network {state}",
                "Muslim professionals network {state} association",
                "Muslim engineers tech professionals association {state}",
            ),
            names=re.compile(r"\b(association|network|chamber|society|council|alliance|federation|chapter|guild|bar)\b", re.I),
        ),
    )
}


def queries_for(kind: Kind, state: str) -> list[str]:
    return [query.format(state=STATES[state]) for query in kind.queries]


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
    """A result that names the state, in full or as its two letters after a city ("Tempe, AZ")."""
    text = f"{hit.title} {hit.text} {hit.url}"
    return bool(re.search(rf"\b{re.escape(STATES[state])}\b", text, re.I) or re.search(rf",\s*{state}\b", text))


def same_state(said: str, state: str) -> bool:
    said = said.strip().lower()
    return not said or said in (state.lower(), STATES[state].lower())


def read_orgs(finder: Finder, kind: Kind, state: str, hits: list[SearchHit]) -> list[dict[str, Any]]:
    """The organizations the AI reads in the results, each tied to a result it really saw."""
    # The state's own results first: a semantic search often answers a query naming a state with pages from others.
    hits = sorted(hits, key=lambda hit: (not in_state(hit, state), not kind.names.search(f"{hit.title} {hit.text}")))[:AI_HITS]
    results = "\n\n".join(f"[{n}] {hit.title}\n{hit.url}\n{excerpt(hit)}" for n, hit in enumerate(hits, start=1))
    reply = finder.ask(
        PROMPT.format(
            what=kind.what, state=STATES[state], goal=kind.goal, one=kind.one, a_one=f"a{'n' if kind.one[0] in 'AEIMU' else ''} {kind.one}",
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
    """Keeps one organization: new, or found again under the same key (or the key rows had before org_key). An MSA too
    vague to reach (no school, no website of its own) is not kept."""
    hit: SearchHit = found["hit"]
    key = org_key(search.kind, state, found["name"], found["school"], found["contact"])
    if key is None:
        return
    org = session.exec(select(OutreachOrg).where(OutreachOrg.key == key)).first() or session.exec(
        select(OutreachOrg).where(OutreachOrg.key == legacy_key(search.kind, state, found["name"], found["school"]))
    ).first()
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
        org.key = key  # a row saved under the key before org_key moves to the new one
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

    steps = [Step(state, STATES[state]) for state in search.states.split(",") if state in STATES]
    return search_job.run(session, search, Plan(steps=steps, read=read, noun=Noun("state", "states"), finder=finder), should_stop)
