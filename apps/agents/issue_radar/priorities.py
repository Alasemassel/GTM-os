"""Content priorities: the questions people ask on forums (the content agent) joined with the searches Google shows the site for
(search_console.py), ranked by what to write or improve first.

Matching is by words, with no AI: a search matches a question when all but one of the search's own words are in the
question, or all of them for a search of one or two words ("automate invoices" matches "How do I automate my invoices?").
Questions that share a search land in one topic, so each topic is one piece of content: the questions it should answer
and the searches it should rank for.

Each topic gets one action:
- write: nobody finds the site for it on Google (no matching search, or an average position past 30);
- improve: the site shows up, past the top 3 but within 30; a better page can climb;
- winning: in the top 3 already.

The score is the extra Google clicks a topic could bring in 90 days if its page climbed: searches times the rise in
click rate, from where the site ranks now to the top 3 (or to first place, for a topic already in the top 3). Click rates
by position are Sistrix's published averages (CTR).

Searches come from the best source a topic has:
- a keyword tool: Google's monthly searches for the topic's short search phrases (seo_volume.py), times 3 for 90 days;
- Search Console impressions, when they are higher (it only counts searches where it showed the site);
- otherwise FORUM_SEARCHES for each time a question was found on a forum: an estimate, marked as one.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .models import ContentQuestion, SearchTerm

FORUM_SEARCHES = 25  # an estimate: Google searches in 90 days for each time a question was found on a forum
TOP = 3.0
REACHABLE = 30.0  # past this average position, a search hardly ever sees the site
GENERIC = 6  # a search that matches more questions than this is too broad to join them into one topic
# Share of searchers who click each organic position on page one: Sistrix, 2020, 80 million keywords on mobile.
# https://www.sistrix.com/blog/why-almost-everything-you-knew-about-google-ctr-is-no-longer-valid/
CTR = {1: 0.285, 2: 0.157, 3: 0.11, 4: 0.08, 5: 0.072, 6: 0.051, 7: 0.04, 8: 0.032, 9: 0.028, 10: 0.025}
PAGE_TWO = 0.01  # Sistrix measured "significantly less than one percent" for each position on page two: 1% is the cap
CTR_SOURCE = "Sistrix, 2020: average click rate by position across 80 million keywords, on mobile"
MIN_GOOGLE_ONLY = 10  # impressions a search needs to stand as a topic with no forum question
BRAND = ("hyko",)  # searches for the brand itself are not content to make
LIMIT = 300
SHOWN = 8  # questions and searches listed per topic

STOPWORDS = frozenset(
    """a about after all also am an and any are as at be been before being best but by can could did do does doing for from get
    getting go going good got had has have having how i if in into is it its just like me more most much my need no not now of
    on one or other our out over own really should so some such than that the their them then there these they this those
    to too up us use using very vs versus want was way we well were what when where which while who why will with would yes
    you your""".split()
)
QUESTION_WORDS = re.compile(r"^(how|what|which|why|when|where|who|is|are|can|could|should|would|do|does|did|will)\b")
SPELLINGS = ((r"\bno[\s-]code\b", "nocode"), (r"\blow[\s-]code\b", "lowcode"), (r"\be-mail", "email"), (r"\bself[\s-]host", "selfhost"), (r"\bon[\s-]prem", "onprem"))


def stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return f"{word[:-3]}y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def words(text: str) -> frozenset[str]:
    text = text.lower()
    for pattern, spelled in SPELLINGS:
        text = re.sub(pattern, spelled, text)
    return frozenset(stem(word) for word in re.findall(r"[a-z0-9]+", text) if word not in STOPWORDS)


def matches(search: frozenset[str], question: frozenset[str]) -> bool:
    """Nearly all of the search's words are in the question: all of one or two, and all but one of three or more."""
    if not search:
        return False
    shared = len(search & question)
    if len(search) <= 2:
        return shared == len(search)
    return shared >= len(search) - 1


NOT_BRAND: set[str] = set()  # names that only look like the brand


def distance(first: str, second: str) -> int:
    """Edits that turn one word into the other: insert, delete, replace, or swap two letters side by side."""
    rows = [list(range(len(second) + 1))]
    for i, a in enumerate(first, start=1):
        row = [i]
        for j, b in enumerate(second, start=1):
            cost = min(rows[-1][j] + 1, row[j - 1] + 1, rows[-1][j - 1] + (a != b))
            if i > 1 and j > 1 and a == second[j - 2] and first[i - 2] == b:
                cost = min(cost, rows[-2][j - 2] + 1)
            row.append(cost)
        rows.append(row)
    return rows[-1][-1]


def is_brand(query: str) -> bool:
    """A search for the brand, misspelled or split included: "hyko app", "hyko ai", "hykoai", "hyk o". Names in NOT_BRAND
    that only look like it don't count."""
    words = [word for word in re.findall(r"[a-z]+", query.lower()) if word not in NOT_BRAND]
    squashed = "".join(words)
    for name in BRAND:
        if name in words:
            return True
        if len(name) <= 4:  # a short name: loose typos of it are other words ("myko", "hydropower"): stay close
            for word in {*words, squashed}:
                if name in word or (word[:1] == name[:1] and abs(len(word) - len(name)) <= 1 and distance(word, name) <= 1):
                    return True
            continue
        for word in {*words, squashed}:
            if len(word) >= len(name) - 1 and distance(word, name) <= (1 if len(word) <= len(name) else 2) and len(word) <= len(name) + 3:
                return True
            if len(word) > len(name) + 1 and distance(word[: len(name) + 1], name) <= 1:  # "wassatweb"
                return True
            if len(word) >= len(name) + 3 and any(  # the name, typed with one slip, inside a longer typo: "twaswatlk"
                distance(word[start : start + size], name) <= 1
                for size in (len(name), len(name) + 1) for start in range(1, len(word) - size + 1)
            ):
                return True
    return False


def worth_writing(query: str) -> bool:
    """A search to suggest writing for: not the brand, and two words or more. A lone word is mostly a typo or a name
    ("whtsaf"), and too broad to write one page for."""
    if is_brand(query) or re.search(r"\.(com|net|org|io|co|app)\b|www\.", query.lower()):  # a site's address
        return False
    return len(re.findall(r"[a-z0-9]+", query.lower())) >= 2


def action_for(position: Optional[float]) -> str:
    if position is None or position > REACHABLE:
        return "write"
    return "winning" if position <= TOP else "improve"


def ctr_at(position: Optional[float]) -> float:
    """The share of searchers who click a result at this average position; between two positions, in proportion."""
    if position is None or position > 21:
        return 0.0
    if position <= 1:
        return CTR[1]
    if position <= 10:
        low = int(position)
        high = min(low + 1, 10)
        return CTR[low] + (CTR[high] - CTR[low]) * (position - low)
    if position <= 11:
        return CTR[10] + (PAGE_TWO - CTR[10]) * (position - 10)
    if position <= 20:
        return PAGE_TWO
    return PAGE_TWO * (21 - position)


def target_for(position: Optional[float]) -> float:
    """Where a better page could reach: the top 3, or first place for a page already there."""
    return 1.0 if position is not None and position <= TOP else TOP


MAX_PHRASE_WORDS, MAX_PHRASE_CHARS = 10, 80  # the longest search a keyword tool will count
MONTHS = 3  # months in Search Console's 90 days


@dataclass
class Volumes:
    """What the keyword tool knows: short search phrases for each forum question, and the monthly searches looked up for
    each phrase. A phrase in `searches` was looked up; None there means Google had no number for it."""

    phrases: dict[int, list[str]] = field(default_factory=dict)  # question id: phrases
    searches: dict[str, Optional[int]] = field(default_factory=dict)  # phrase: monthly searches


def countable(phrase: str) -> bool:
    """A search a keyword tool can count: short enough, and not a search for Hyko itself."""
    return bool(phrase) and len(phrase) <= MAX_PHRASE_CHARS and len(phrase.split()) <= MAX_PHRASE_WORDS and not is_brand(phrase)


def phrases_of(questions: list[ContentQuestion], terms: list[SearchTerm], volumes: Volumes) -> list[str]:
    """A topic's search phrases: the searches Google already shows the site for, then the ones named for its questions."""
    found: list[str] = []
    for phrase in [" ".join(term.query.lower().split()) for term in terms] + [
        phrase for question in questions for phrase in volumes.phrases.get(question.id or 0, [])
    ]:
        if countable(phrase) and phrase not in found:
            found.append(phrase)
    return found


def monthly_of(phrases: list[str], volumes: Volumes) -> Optional[int]:
    """Monthly searches across a topic's phrases, or None if none was looked up. Google merges close variants ("ai
    agent", "ai agents") and gives each the merged number, so phrases with the same words and the same number count once."""
    looked = [phrase for phrase in phrases if phrase in volumes.searches]
    if not looked:
        return None
    seen: set[tuple[frozenset[str], Optional[int]]] = set()
    total = 0
    for phrase in looked:
        key = (words(phrase), volumes.searches[phrase])
        if key in seen:
            continue
        seen.add(key)
        total += volumes.searches[phrase] or 0
    return total


def demand_of(impressions: int, forum: int, monthly: Optional[int] = None) -> tuple[int, str]:
    """Searches in 90 days, and where the number comes from. A keyword tool's count wins when there is one, unless Search
    Console counted more; without one, Google's impressions or the forum estimate, whichever is higher. Search Console
    only counts searches where it showed the site, so it undercounts a topic the site barely ranks for."""
    if monthly is not None:
        tool = monthly * MONTHS
        return (impressions, "google") if impressions and impressions > tool else (tool, "keyword_tool")
    estimate = FORUM_SEARCHES * forum
    if impressions and impressions >= estimate:
        return impressions, "google"
    if estimate:
        return estimate, "forums"
    return 0, "none"


def gain_reason(position: Optional[float], target: float) -> str:
    """The second half of every score, in words."""
    now, then = ctr_at(position), ctr_at(target)
    goal = "first place" if target == 1 else f"the top {TOP:.0f}"
    if position is None:
        return f"Google hasn't shown the site for it, so it gets no clicks now. A page in {goal} gets about {then:.0%} of searchers."
    if position <= 1:
        return "Already first: no extra clicks to gain from climbing."
    return f"Around position {position:.0f}, about {now:.1%} of searchers click. In {goal}, about {then:.0%} do."


RULES = {
    "ctr": CTR, "page_two": PAGE_TWO, "ctr_source": CTR_SOURCE, "forum_searches": FORUM_SEARCHES, "months": MONTHS,
    "top": TOP, "reachable": REACHABLE, "min_google_only": MIN_GOOGLE_ONLY,
}


def reason_for(action: str, position: Optional[float], forum: int, impressions: int) -> str:
    asked = f"Asked {forum} {'time' if forum == 1 else 'times'} on forums" if forum else "Not asked on the forums searched yet"
    if position is None:
        return f"{asked}, and Google hasn't shown your site for any search about it. Write a page that answers it."
    if action == "write":
        return f"{asked}. Google shows your site for it, but only around position {position:.0f}, where almost nobody looks. Write a page aimed at it."
    if action == "improve":
        return f"{asked}. Your page sits around position {position:.0f} for {impressions:,} impressions. Improving it could reach the top 3, where most clicks go."
    return f"{asked}. You're already around position {position:.0f}. Keep the page up to date; first place is the only gain left."


class Groups:
    """Union-find over question ids."""

    def __init__(self, ids: Iterable[int]):
        self.parent = {qid: qid for qid in ids}

    def find(self, qid: int) -> int:
        while self.parent[qid] != qid:
            self.parent[qid] = self.parent[self.parent[qid]]
            qid = self.parent[qid]
        return qid

    def join(self, first: int, second: int) -> None:
        a, b = self.find(first), self.find(second)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def question_view(question: ContentQuestion) -> dict[str, Any]:
    return {
        "id": question.id, "question": question.question, "angle": question.angle, "audience": question.audience,
        "topic": question.topic, "url": question.url, "seen": question.seen, "status": question.status,
    }


def term_view(term: SearchTerm) -> dict[str, Any]:
    return {
        "query": term.query, "clicks": term.clicks, "impressions": term.impressions, "position": term.position, "page": term.page,
        "asked": bool(QUESTION_WORDS.match(term.query)),
    }


def topic_of(questions: list[ContentQuestion], terms: list[SearchTerm], key: str, title: str = "", volumes: Optional[Volumes] = None) -> dict[str, Any]:
    volumes = volumes or Volumes()
    questions = sorted(questions, key=lambda question: (-question.seen, question.id or 0))
    terms = sorted(terms, key=lambda term: (-term.impressions, term.position))
    impressions, clicks = sum(term.impressions for term in terms), sum(term.clicks for term in terms)
    position = round(sum(term.position * term.impressions for term in terms) / impressions, 1) if impressions else None
    forum = sum(question.seen for question in questions)
    action = action_for(position)
    phrases = phrases_of(questions, terms, volumes)
    monthly = monthly_of(phrases, volumes)
    demand, basis = demand_of(impressions, forum, monthly)
    target = target_for(position)
    now, then = ctr_at(position), ctr_at(target)
    extra = round(demand * max(0.0, then - now), 1)
    pages = Counter[str]()
    for term in terms:
        pages[term.page] += term.impressions
    kinds = Counter(question.topic for question in questions)
    return {
        "key": key,
        "title": title or (questions[0].question if questions else terms[0].query),
        "kind": "search" if title else "questions",
        "angle": next((question.angle for question in questions if question.angle), ""),
        "action": action,
        "score": extra,  # extra Google clicks in 90 days if the page climbed
        "breakdown": {
            "impressions": impressions, "forum_seen": forum, "forum_searches": FORUM_SEARCHES, "forum_estimate": FORUM_SEARCHES * forum,
            "demand": demand, "basis": basis, "position": position, "ctr_now": round(now, 4),
            "target": target, "ctr_target": round(then, 4), "extra_clicks": extra, "gain_reason": gain_reason(position, target),
            "matched_searches": len(terms), "matched_questions": len(questions),
            "monthly_searches": monthly,
            "phrases": [{"phrase": phrase, "searches": volumes.searches.get(phrase), "looked_up": phrase in volumes.searches} for phrase in phrases],
        },
        "reason": reason_for(action, position, forum, impressions),
        "topic": kinds.most_common(1)[0][0] if kinds else None,
        "audiences": sorted({question.audience for question in questions}),
        "forum": {"questions": len(questions), "seen": forum},
        "google": {"impressions": impressions, "clicks": clicks, "position": position, "ctr": round(clicks / impressions, 3) if impressions else None},
        "page": pages.most_common(1)[0][0] if pages else "",
        "questions": [question_view(question) for question in questions[:SHOWN]],
        "terms": [term_view(term) for term in terms[:SHOWN]],
    }


def build(questions: list[ContentQuestion], terms: list[SearchTerm], limit: Optional[int] = LIMIT, volumes: Optional[Volumes] = None) -> list[dict[str, Any]]:
    """Every topic, highest score first: the first `limit` of them, or all with limit=None, to filter before limiting."""
    questions = [question for question in questions if question.id is not None and question.status in ("new", "saved")]
    terms = [term for term in terms if not is_brand(term.query) and term.impressions > 0]
    question_words = {question.id: words(question.question) for question in questions}
    by_id = {question.id: question for question in questions}
    groups = Groups(by_id)  # type: ignore[arg-type]
    matched: dict[int, list[int]] = {}  # term index: question ids
    for index, term in enumerate(terms):
        search = words(term.query)
        ids = [qid for qid, said in question_words.items() if matches(search, said)]
        if ids:
            matched[index] = ids
        if 1 < len(ids) <= GENERIC:
            for qid in ids[1:]:
                groups.join(ids[0], qid)  # type: ignore[arg-type]
    members: dict[int, list[ContentQuestion]] = {}
    for qid, question in by_id.items():
        members.setdefault(groups.find(qid), []).append(question)  # type: ignore[arg-type]
    linked: dict[int, list[SearchTerm]] = {}
    topics: list[dict[str, Any]] = []
    for index, term in enumerate(terms):
        ids = matched.get(index, [])
        if 0 < len(ids) <= GENERIC:
            linked.setdefault(groups.find(ids[0]), []).append(term)  # type: ignore[arg-type]
        elif len(ids) > GENERIC or term.impressions >= MIN_GOOGLE_ONLY:
            # a broad search, or one no question asks: a topic of its own, with the questions it touches
            related = sorted((by_id[qid] for qid in ids), key=lambda question: -question.seen)  # all count; topic_of shows SHOWN
            topics.append(topic_of(related, [term], f"s:{term.query}", title=term.query, volumes=volumes))
    for root, group in members.items():
        topics.append(topic_of(group, linked.get(root, []), f"q:{root}", volumes=volumes))
    topics.sort(key=lambda topic: (-topic["score"], -topic["forum"]["seen"], -topic["google"]["impressions"], topic["title"]))
    return topics if limit is None else topics[:limit]
