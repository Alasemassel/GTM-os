"""What the agents do once every AI provider's daily limit is used up: keyword rules instead of the model.

The searches and the store scraping need no AI, so they keep running (Firecrawl, then Tavily, then DuckDuckGo). Only the
reading changes: fixed keyword rules decide what is kept and where it goes. They are coarser than the model, so every
find made this way says so, and the run's note says from where on the rules took over.
"""

import re
from datetime import date
from typing import Any, Optional

from .agents import Assignment, IssueRef, RawComplaint
from .agents.reddit import looks_like_a_problem
from .agents.search import SearchHit, Window

MARK = "Keyword match, not read by AI"

# Issues Radar: a complaint's theme, and the broad issue it is filed under, by the first rule its text matches.
THEMES: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (theme, title, re.compile(pattern, re.IGNORECASE))
    for theme, title, pattern in (
        ("Pricing", "Pricing, credits and usage limits", r"\b(pric\w*|expensive|costs?|credits?|tasks? limit|operations? limit|executions? limit|usage limit|overage|billing|billed|charged?|subscription|plan limits?|paywall)\b"),
        ("Reliability", "Runs failing, bugs and outages", r"\b(crash\w*|bug\w*|glitch\w*|outage|down|error\w*|fail\w*|broke|broken|stopped working|timeouts?|timed out|flaky|unreliable|hallucinat\w*)\b"),
        ("Learning", "Hard to learn and set up", r"\b(learning curve|steep|complicated|complex|confusing|hard to (learn|use|set up|understand)|too technical|need(s)? (a )?developer|documentation|docs)\b"),
        ("Integrations", "Missing or broken integrations", r"\b(integrations?|connectors?|api keys?|oauth|webhooks?|doesn'?t (connect|integrate)|no (integration|connector)|sync\w*)\b"),
        ("Privacy", "Data privacy and self-hosting", r"\b(privacy|gdpr|data (leak|security|residency)|self.?host\w*|on.?prem\w*|compliance|soc ?2|security review|where (my|our) data)\b"),
        ("Support", "Customer support", r"\b(support|customer service|no (one|reply|response)|never (replied|responded|answered)|ticket)\b"),
        ("UX", "Confusing interface or missing features", r"\b(clunky|interface|ui|ux|design|missing feature|can'?t find|hard to use|slow editor|canvas)\b"),
    )
)
OTHER = ("Other", "Other complaints")
STORE_SOURCES = ("app_store", "google_play")  # stores.STORES; a low rating makes a review a complaint
STOP_WORDS = frozenset(
    "the a an and or of to in on for with my is are was were not no be been it this that app account issue issues problem problems".split()
)


def words(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9']+", text.lower()) if len(word) > 2 and word not in STOP_WORDS}


def group_one(complaint: RawComplaint, issues: list[IssueRef], keep_all: bool) -> Assignment:
    text = f"{complaint.summary} {complaint.text}"
    # Not dropped outright: a store review is kept whatever its words, so it still needs an issue to go to.
    keep = keep_all or looks_like_a_problem(text)
    found = words(text)
    # An existing issue whose title's words are all in the complaint: the AI's sharper issues are used when they fit.
    for issue in issues:
        title_words = words(issue.title)
        if len(title_words) >= 2 and title_words <= found:
            return Assignment(issue_id=issue.id, title=issue.title, keep=keep)
    matched = next(((theme, title) for theme, title, rule in THEMES if rule.search(text)), None)
    if matched is None:
        # No rule names its problem: it stays "not grouped yet" for the next run's AI to place, rather than filling a
        # catch-all issue that nothing ever sorts again. Forum or web text that doesn't sound like a problem is dropped.
        return Assignment(issue_id=None, title="", keep=keep or complaint.source in STORE_SOURCES)
    theme, title = matched
    return Assignment(issue_id=None, title=title, theme=theme, keep=keep)


def group_by_rules(complaints: list[RawComplaint], issues: list[IssueRef], keep_all: bool = False) -> list[Assignment]:
    """Issues Radar's grouping without AI. `keep` is False for text that doesn't sound like a problem; the pipeline still
    keeps store reviews, whose low rating makes them complaints, and `keep_all` marks every one kept."""
    return [group_one(complaint, issues, keep_all) for complaint in complaints]


# The events finder: an event is a result whose title names an event and one of the topics, with a start date in its text.
EVENT = re.compile(
    r"\b(conference|summit|forum|expo|exhibition|congress|convention|week|festival|meetup|symposium|dialogues?|roundtable|"
    r"awards|fair|show|hackathon|demo day|retreat|gathering|salon|rencontres?|journées?)\b",
    re.IGNORECASE,
)
TOPIC = re.compile(
    r"\b(ai|a\.i\.|artificial intelligence|intelligence artificielle|ia|genai|generative|llm|agents?|agentic|automation|"
    r"automatisation|no-?code|low-?code|machine learning|data|cio|digital transformation|transformation numérique)\b",
    re.IGNORECASE,
)
# Longest first, so a place is taken whole: "United Kingdom" before "UK".
COUNTRY_WORDS = {
    "France": r"france",
    "United Kingdom": r"united kingdom|great britain|england|scotland|u\.k\.|uk",
    "Germany": r"germany|deutschland",
    "Netherlands": r"the netherlands|netherlands|holland",
    "Belgium": r"belgium|belgique|belgië",
    "Spain": r"spain|españa",
    "Switzerland": r"switzerland|suisse|schweiz",
    "United States": r"united states of america|united states|usa|u\.s\.a?\.",
}
# The cities an event is most likely in, biggest first: the first one a result names is taken for the event's.
CITY_NAMES = {
    "France": ("Paris", "Lyon", "Marseille", "Toulouse", "Lille", "Bordeaux", "Nantes", "Nice", "Strasbourg", "Montpellier", "Rennes"),
    "United Kingdom": ("London", "Manchester", "Birmingham", "Edinburgh", "Glasgow", "Leeds", "Bristol", "Cambridge", "Oxford"),
    "Germany": ("Berlin", "Munich", "Hamburg", "Frankfurt", "Cologne", "Stuttgart", "Düsseldorf"),
    "Netherlands": ("Amsterdam", "Rotterdam", "Utrecht", "The Hague", "Eindhoven"),
    "Belgium": ("Brussels", "Bruxelles", "Antwerp", "Ghent", "Liège"),
    "Spain": ("Madrid", "Barcelona", "Valencia", "Bilbao", "Málaga"),
    "Switzerland": ("Zurich", "Geneva", "Genève", "Lausanne", "Basel", "Bern"),
    "United States": ("New York", "San Francisco", "Las Vegas", "Austin", "Boston", "Chicago", "Los Angeles", "Seattle",
                      "Washington", "Atlanta", "Miami", "Denver", "San Jose", "San Diego"),
}
CITY_SPELLINGS = {"Bruxelles": "Brussels", "Genève": "Geneva"}
STATES = r"california|new york|texas|nevada|massachusetts|washington|illinois|florida|georgia|colorado"
PLACES = {
    country: rf"\b({words}|{'|'.join(re.escape(city.lower()) for city in CITY_NAMES[country])}"
    rf"{'|' + STATES if country == 'United States' else ''})\b"
    for country, words in COUNTRY_WORDS.items()
}
MONTHS = {name: number for number, names in enumerate((
    ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
    ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"), ("dec", "december"),
), start=1) for name in names}
MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
DAY_FIRST = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*[-–]\s*(\d{{1,2}})(?:st|nd|rd|th)?)?\s+{MONTH},?\s+(20\d\d)\b", re.IGNORECASE)
MONTH_FIRST = re.compile(rf"\b{MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*[-–]\s*(\d{{1,2}}))?,?\s+(20\d\d)\b", re.IGNORECASE)
MONTH_ONLY = re.compile(rf"\b{MONTH}\s+(20\d\d)\b", re.IGNORECASE)
ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
# Search snippets open with the page's own date ("Sep 8, 2026 · ...", "3 weeks ago - ..."): not the event's.
PUBLISHED = re.compile(
    rf"^\s*(?:{MONTH}\s+\d{{1,2}},?\s+20\d\d|\d{{1,2}}\s+{MONTH}\s+20\d\d|\d+\s+(?:minutes?|hours?|days?|weeks?|months?)\s+ago)\s*[·\-–]\s*",
    re.IGNORECASE,
)
TITLE_YEAR = re.compile(r"\b(20\d\d)\b")
RAW_CHARS = 6000  # an event page gives its dates near the top; further down they are often other events'
# Posts are titled with who posted them ("Paris News on Facebook: ..."), not the event: the AI can read them, the rules can't.
SOCIAL = ("facebook.com", "instagram.com", "//x.com", "twitter.com", "linkedin.com/posts", "tiktok.com", "youtube.com")
# A recap of an edition that took place, or a listicle: not an event's own page.
NOT_AN_EVENT_PAGE = re.compile(
    r"\b(conclude[sd]?|closes|closed|wraps? up|wrapped up|recap|highlights|took place|best|top \d+|ideas|tips|how to)\b",
    re.IGNORECASE,
)


def without_published(snippet: str) -> str:
    for _ in range(2):  # "3 weeks ago - 8 May 2026 · ..." opens with two
        snippet = PUBLISHED.sub("", snippet, count=1)
    return snippet


def title_year(title: str, window: Window) -> Optional[tuple[date, Optional[date], str]]:
    """An upcoming edition announced by its year only: "AI Agents Summit 2027". As with the AI, a year at the start
    of a window that opens late in that year is most likely an edition already past."""
    for match in TITLE_YEAR.finditer(title):
        year = int(match.group(1))
        if window[0].year <= year <= window[1].year and not (year == window[0].year and window[0].month > 6):
            return date(year, 1, 1), None, "year"
    return None


def safe_date(year: int, month: int, day: int) -> Optional[date]:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def dates_in(text: str) -> list[tuple[date, Optional[date], str]]:
    """Every start date the text gives, with its end and how exact it is: "3-4 February 2027", "Feb 3, 2027", "May 2027"."""
    found: list[tuple[date, Optional[date], str]] = []
    for match in DAY_FIRST.finditer(text):
        month, year = MONTHS[month_key(match.group(3))], int(match.group(4))
        start = safe_date(year, month, int(match.group(1)))
        if start:
            found.append((start, safe_date(year, month, int(match.group(2))) if match.group(2) else None, "day"))
    for match in MONTH_FIRST.finditer(text):
        month, year = MONTHS[month_key(match.group(1))], int(match.group(4))
        start = safe_date(year, month, int(match.group(2)))
        if start:
            found.append((start, safe_date(year, month, int(match.group(3))) if match.group(3) else None, "day"))
    for match in ISO.finditer(text):
        start = safe_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if start:
            found.append((start, None, "day"))
    if not found:
        for match in MONTH_ONLY.finditer(text):
            found.append((date(int(match.group(2)), MONTHS[month_key(match.group(1))], 1), None, "month"))
    return found


def month_key(name: str) -> str:
    name = name.lower().rstrip(".")
    return "sep" if name.startswith("sep") else name if name in MONTHS else name[:3]


def event_name(title: str, country: str = "") -> str:
    """A result's title without the site's name, the year and a trailing place: "AI Agents Summit 2027 | Events",
    "International AI Expo, Paris, France" → the summit, the expo."""
    parts = re.split(r"\s+[|–—]\s+|\s+-\s+", title)
    name = next((part for part in parts if EVENT.search(part)), parts[0])  # "About | AI Agents Forum": the forum
    name = MONTH_FIRST.sub(" ", DAY_FIRST.sub(" ", name))  # "AI Agents Summit, Paris, 12-13 March 2027": not the name
    name = re.sub(r"\s+", " ", re.sub(r"\b20\d\d\b", " ", name)).strip(" ,:-")
    name = re.sub(r"\s+(in|at|on|for|of)$", "", name, flags=re.IGNORECASE)  # "... Expo in 2027" lost its year
    if country:
        place = re.compile(PLACES[country], re.IGNORECASE)
        pieces = [piece.strip() for piece in name.split(",")]
        while len(pieces) > 1 and not place.sub("", pieces[-1]).strip(" .,"):
            pieces.pop()
        name = ", ".join(pieces)
    return name


def city_in(country: str, *texts: str) -> str:
    """The first city of the country that the title, then the rest of the result, names."""
    for text in texts:
        for city in (*CITY_NAMES[country], *CITY_SPELLINGS):
            if re.search(rf"\b{re.escape(city)}\b", text, re.IGNORECASE):
                return CITY_SPELLINGS.get(city, city)
    return ""


def keyword_events(country: str, hits: list[SearchHit], window: Window) -> list[dict[str, Any]]:
    """The events finder's reading without AI. Only results that give a start date inside the window, or an upcoming year in their
    title: a guessed date is worse than none."""
    from .finder import within

    place = re.compile(PLACES[country], re.IGNORECASE)
    elsewhere = re.compile("|".join(pattern for other, pattern in PLACES.items() if other != country), re.IGNORECASE)
    events = []
    for hit in hits:
        text = f"{hit.title} {without_published(hit.text)} {hit.raw[:RAW_CHARS]}"
        name = event_name(hit.title, country)
        if not name or not EVENT.search(hit.title) or not TOPIC.search(text) or not place.search(text):
            continue
        if any(site in hit.url for site in SOCIAL) or NOT_AN_EVENT_PAGE.search(hit.title):
            continue
        if elsewhere.search(hit.title) and not place.search(hit.title):  # "AI Forum in Berlin" isn't France's
            continue
        dated = next(((start, end, known) for start, end, known in dates_in(text) if within(start, window, known)), None)
        dated = dated or title_year(hit.title, window)
        if dated is None:
            continue
        start, end, known = dated
        events.append({
            "name": name[:200], "start_date": start, "end_date": end if end and end >= start else None,
            "date_known": known, "date_exact": known == "day", "city": city_in(country, hit.title, hit.text, hit.raw[:RAW_CHARS]), "country": country,
            "topic": "", "summary": MARK + ".", "url": hit.url,
        })
    return events
