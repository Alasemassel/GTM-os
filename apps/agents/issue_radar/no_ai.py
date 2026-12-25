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

# Agent 1: a complaint's theme, and the broad issue it is filed under, by the first rule its text matches.
THEMES: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (theme, title, re.compile(pattern, re.IGNORECASE))
    for theme, title, pattern in (
        ("Trust", "Account locked, frozen or closed", r"\b(locked|froze|frozen|freez\w*|restricted|closed my account|account (was )?closed|suspended)\b"),
        ("Trust", "Scam or fraud concerns", r"\b(scam\w*|fraud\w*|stole|stolen|theft|unauthori[sz]ed|hacked)\b"),
        ("Funding", "Withdrawals and transfers", r"\b(withdraw\w*|deposit\w*|transfer\w*|acats?|payout|cash out|bank link\w*|funds? (are |is )?(stuck|held|missing))\b"),
        ("Fees", "Fees and charges", r"\b(fees?|charged?|charges|expensive|overcharg\w*|subscription|pricing|commission)\b"),
        ("Support", "Customer support", r"\b(support|customer service|no (one|reply|response)|never (replied|responded|answered)|hold for|chat bot|chatbot|ticket)\b"),
        ("Reliability", "App crashes, bugs and outages", r"\b(crash\w*|bug\w*|glitch\w*|outage|down|error\w*|won'?t (load|open|work)|log ?in|sign ?in|loading)\b"),
        ("Tax", "Tax documents", r"\b(tax\w*|1099|w-?8|w-?9|cost basis)\b"),
        ("UX", "Confusing app or missing features", r"\b(confusing|clunky|interface|ui|ux|design|missing feature|can'?t find|hard to use)\b"),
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
    """Agent 1's grouping without AI. `keep` is False for text that doesn't sound like a problem; the pipeline still
    keeps store reviews, whose low rating makes them complaints, and `keep_all` marks every one kept."""
    return [group_one(complaint, issues, keep_all) for complaint in complaints]


# Agent 2: a news result is a deal when it names the company, Israel and a deal word; its kind is the first rule matched.
ISRAEL = re.compile(r"\b(israel\w*|tel aviv|jerusalem|haifa|herzliya|idf|west bank|golan)\b", re.IGNORECASE)
DEAL_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(pattern, re.IGNORECASE))
    for kind, pattern in (
        ("settlements", r"\b(settlements?|west bank|east jerusalem|golan heights|occupied territor\w*)\b"),
        ("government_military", r"\b(idf|israel defen[cs]e forces|ministry of defen[cs]e|imod|israeli (army|military|government|air force|navy)|defen[cs]e contract)\b"),
        ("israeli_company", r"\b(acquir\w*|acquisition|buys?|bought|invest\w*|stake in|partner\w*|merger|startup)\b"),
        ("operations", r"\b(r&d|research (and|&) development|cent(er|re)|office|campus|factory|plant|fab|data ?cent(er|re)|hiring|expan\w*|opens?|opened)\b"),
    )
)


def keyword_deals(company: str, hits: list[SearchHit], window: Window) -> list[dict[str, Any]]:
    """Agent 2's reading without AI. Only results dated inside the window: an undated result can't be checked."""
    from .screen import find_date, within

    name = re.compile(rf"(?<!\w){re.escape(company)}(?!\w)", re.IGNORECASE)
    deals = []
    for hit in hits:
        text = f"{hit.title} {hit.text}"
        day = find_date("", hit.published)
        if not name.search(text) or not ISRAEL.search(text) or day is None or not within(day, window):
            continue
        kind = next((kind for kind, rule in DEAL_KINDS if rule.search(text)), None)
        if kind is None:
            continue
        deals.append({"kind": kind, "deal_date": day, "summary": f"{MARK}: {hit.title}"[:400], "url": hit.url, "title": hit.title[:200]})
    return deals


# Agent 3: an event is a result whose title names an event and one of the topics, with a start date in its text.
EVENT = re.compile(
    r"\b(conference|summit|forum|expo|exhibition|congress|convention|week|festival|meetup|symposium|dialogues?|roundtable|"
    r"awards|fair|show|hackathon|demo day|retreat|gathering)\b",
    re.IGNORECASE,
)
TOPIC = re.compile(
    r"\b(islamic|halal|muslim\w*|shari'?ah?|takaful|sukuk|ummah|zakat|waqf|ijarah?|murabaha|ethical finance|ifn)\b", re.IGNORECASE
)
# Longest first, so a place is taken whole: "Saudi Arabia" before "Saudi".
COUNTRY_WORDS = {
    "United States": r"united states of america|united states|usa|u\.s\.a?\.|america",
    "United Arab Emirates": r"united arab emirates|uae|u\.a\.e\.|emirates",
    "Qatar": r"state of qatar|qatar",
    "Saudi Arabia": r"kingdom of saudi arabia|saudi arabia|saudi|ksa",
}
# The cities an event is most likely in, biggest first: the first one a result names is taken for the event's.
CITY_NAMES = {
    "United States": ("New York", "Chicago", "Houston", "Dallas", "Los Angeles", "Washington", "San Francisco", "Atlanta",
                      "Detroit", "Boston", "Seattle", "Miami", "Orlando", "Philadelphia", "Minneapolis", "Austin", "San Jose"),
    "United Arab Emirates": ("Dubai", "Abu Dhabi", "Sharjah", "Ajman", "Ras Al Khaimah"),
    "Qatar": ("Doha", "Lusail"),
    "Saudi Arabia": ("Riyadh", "Jeddah", "Dammam", "Khobar", "Makkah", "Madinah", "Medina", "NEOM", "AlUla"),
}
CITY_SPELLINGS = {"Jiddah": "Jeddah", "Mecca": "Makkah", "Medina": "Madinah"}
STATES = r"texas|california|illinois|michigan|virginia|new jersey|maryland|georgia|florida|minnesota"
PLACES = {
    country: rf"\b({words}|{'|'.join(re.escape(city.lower()) for city in CITY_NAMES[country])}"
    rf"{'|jiddah|mecca' if country == 'Saudi Arabia' else ''}{'|' + STATES if country == 'United States' else ''})\b"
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
# Posts are titled with who posted them ("Doha News on Facebook: ..."), not the event: the AI can read them, the rules can't.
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
    """An upcoming edition announced by its year only: "Islamic Finance Summit 2027". As with the AI, a year at the start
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
    """A result's title without the site's name, the year and a trailing place: "Islamic Fintech Summit 2027 | Events",
    "Saudi International Halal Expo, Riyadh, Saudi Arabia" → the summit, the expo."""
    parts = re.split(r"\s+[|–—]\s+|\s+-\s+", title)
    name = next((part for part in parts if EVENT.search(part)), parts[0])  # "About | Islamic Fintech Forum": the forum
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
    """Agent 3's reading without AI. Only results that give a start date inside the window, or an upcoming year in their
    title: a guessed date is worse than none."""
    from .screen import within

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
        if elsewhere.search(hit.title) and not place.search(hit.title):  # "Islamic Fintech Forum in Madinah" isn't the UAE's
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
