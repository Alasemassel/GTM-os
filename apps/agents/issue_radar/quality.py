"""Rules that keep web pages that are not complaints out of Issue Radar, and say what a stored complaint can be trusted for.

The web sweep reads whole pages: app reviews written by publishers, how-to guides, promotion terms, statistics tables,
company descriptions. A passage from those can mention pricing or failed runs without anyone complaining. A complaint is
someone's own experience ("I", "my") or a report of what users say ("customers complain", "users report").
"""

import re
from datetime import datetime, timedelta, timezone

# A source that shows no date gets the moment it was read as its posting date (sweep.hit_time, collector.to_datetime,
# youtube). Those complaints say nothing about when people complained, so trends leave them out.
UNDATED = timedelta(hours=1)

FIRST_PERSON = re.compile(r"\b(i|i'm|i've|i'd|i'll|my|me|mine)\b", re.IGNORECASE)
REPORTED = re.compile(
    r"\b(users?|customers?|clients?|people|investors?|members?|reviewers?)\s+(report(ed|s)?|complain(ed|s)?|say|said|claim(ed|s)?|"
    r"are\s+(angry|frustrated|furious|unable)|were\s+(unable|locked|charged)|can't|cannot|couldn't)\b"
    r"|\bcomplaints?\s+(about|over|that|of|regarding)\b",
    re.IGNORECASE,
)
# News of something that happened to users counts too: it is the evidence behind a Trust issue.
INCIDENT = re.compile(
    r"\b(data\s+breach|breach(ed)?|hack(ed|ers?)|class\s+action|lawsuits?|sued|fined|penalt(y|ies)|settle(d|ment)|outages?|"
    r"froze\s+accounts|frozen\s+accounts|alleg(es|ed|ations?)|enforcement\s+actions?)\b",
    re.IGNORECASE,
)
# Page furniture and publisher copy: a passage carrying one of these is an article, a guide, terms or a listing.
NOT_A_COMPLAINT = re.compile(
    r"\|\s*-{3,}\s*\||^\s*title:|\breview\s+20\d\d\b|\bfeatures,\s+fees,?\s+and\b|\bpros\s+and\s+cons\b|\brelated\s+posts\b"
    r"|\beditorial\s+(information|team|policy)\b|\bfind\s+company\s+contact\b|\bcampaign\s+period\b|\bqualifying\s+deposit\b"
    r"|\bterms\s+and\s+conditions\b|\bhow\s+to\s+\w+.{0,40}\[explained\]|\bwe\s+may\s+earn\s+a\s+commission\b"
    r"|\baffiliate\s+(link|disclosure)\b|\bsign\s+up\s+(now|today)\b|\bshare\s+your\s+own\s+experience\b|\bcopied\s+to\s+clipboard\b|\bplease\s+provide\s+the\s+url\b"
    r"|\bis\s+\w+\s+down\s+or\s+not\s+working\b",
    re.IGNORECASE | re.MULTILINE,
)
TABLE_CELLS = 6  # more pipes than this and the passage is a table


MARKDOWN = [
    (re.compile(r"!\[[^\]]*\]\([^)]*\)"), ""),  # images
    (re.compile(r"\[([^\]]*)\]\((?:https?://|/)[^)]*\)"), r"\1"),  # [text](url) -> text
    (re.compile(r"\]\((?:https?://|/)[^)]*\)"), ""),  # the tail of a link whose start an excerpt cut off
    (re.compile(r"(?m)^\s{0,3}#{1,6}\s+"), ""),  # headings
    (re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1"), r"\2"),  # bold
    (re.compile(r"\*\*|__"), ""),  # a bold marker cut off by an excerpt
]


def plain_markdown(text: str) -> str:
    """Scraped pages arrive as Markdown; a complaint is shown as plain text, so "## Heading" and "**](url)" go."""
    for pattern, replacement in MARKDOWN:
        text = pattern.sub(replacement, text)
    return text


def fix_mojibake(text: str) -> str:
    """Pages decoded with the wrong charset leave U+FFFD where a curly quote or dash was. Between letters it was an
    apostrophe ("haven�t"), elsewhere a dash or a quote: a plain dash reads fine in both cases."""
    if "�" not in text:
        return text
    text = re.sub(r"(?<=\w)�(?=\w)", "'", text)
    text = re.sub(r"\s�\s", " - ", text)
    return text.replace("�", "")


def page_furniture(text: str) -> bool:
    """A table, an error page, publisher copy or terms: never a complaint, whoever passed it on."""
    return text.count("|") > TABLE_CELLS or bool(NOT_A_COMPLAINT.search(text))


def reads_like_a_complaint(text: str) -> bool:
    """Someone's own experience, a report of what users say or news of what happened to them, and not page furniture or
    publisher copy."""
    if page_furniture(text):
        return False
    return bool(FIRST_PERSON.search(text) or REPORTED.search(text) or INCIDENT.search(text))


def aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def undated(posted: datetime, found: datetime) -> bool:
    """True when the posting date is only when the complaint was read: its source showed no date."""
    return abs(aware(posted) - aware(found)) < UNDATED
