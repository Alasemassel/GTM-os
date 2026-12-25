"""Agent 4: content ideas. Finds the questions people ask about Islamic and Shariah finance and about US finance in
general, for audiences the user chooses and edits: new investors, experienced investors, finance professionals, high net
worth individuals, or any other.

For each audience and topic, a few set searches of forums and Q&A sites (Reddit, Quora, Bogleheads, Stack Exchange,
IslamQA), with the audience's own search words added. Then one AI call reads the results and lists the real questions in
them that this audience would ask, each rewritten as one plain question with an idea for a post that answers it. The
searches cost no AI. When every AI provider's daily limit is used up, keyword rules keep the results whose title is a
question instead (see keyword_questions). Questions are kept across searches: one found again counts once more and keeps
the status you gave it (saved, used, dismissed).
"""

import re
from urllib.parse import urlsplit
from dataclasses import dataclass
from typing import Any, Callable, Optional

from sqlmodel import Session, select

from .agents.search import SearchHit
from .conferences import Finder
from .models import Audience, ContentQuestion, ContentSearch, utcnow
from .screen import cited, parse_rows
from . import search_job
from .search_job import Noun, Outcome, Plan, Step

HITS_PER_QUERY = 8
AI_HITS = 30  # results the AI reads per audience and topic
HIT_CHARS = 700
QUESTION_CHARS = 300
STATUSES = ("new", "saved", "used", "dismissed")


@dataclass(frozen=True)
class Topic:
    key: str
    label: str
    queries: tuple[str, ...]
    domains: tuple[str, ...]
    words: "re.Pattern[str]"  # what a result must mention to count as this topic, for the keyword rules


TOPICS: dict[str, Topic] = {
    topic.key: topic
    for topic in (
        Topic(
            key="islamic",
            label="Islamic and Shariah finance",
            queries=(
                "is it halal to invest in",
                "shariah compliant investing question",
                "halal stocks ETF 401k question",
                "zakat on stocks retirement question",
                "riba mortgage interest halal alternative",
            ),
            domains=("reddit.com", "quora.com", "islamqa.info", "money.stackexchange.com"),
            words=re.compile(r"halal|haram|shariah|sharia|islamic|muslim|riba|zakat|sukuk|takaful|murabaha|interest", re.I),
        ),
        Topic(
            key="us",
            label="US finance and investing",
            queries=(
                "how should I invest question",
                "401k IRA Roth question",
                "taxes brokerage account question",
                "index funds ETF portfolio question",
                "retirement savings advice question",
            ),
            domains=("reddit.com", "quora.com", "bogleheads.org", "money.stackexchange.com"),
            words=re.compile(r"invest|401k|ira\b|roth|stock|etf|fund|tax|retire|brokerage|portfolio|mortgage|bond|savings|wealth|estate", re.I),
        ),
    )
}

# The audiences a first look starts with. The user can rename, change or remove them, and add their own.
DEFAULT_AUDIENCES = (
    ("New investors", "People starting to invest: little experience, unsure about the basics, accounts and first steps.", "beginner first time"),
    ("Experienced investors", "People who already invest on their own and ask about strategy, allocation, taxes and specific products.", "portfolio allocation"),
    ("Finance professionals", "Advisors, planners, analysts and others who work in finance and ask on behalf of clients or for their work.", "financial advisor clients"),
    ("High net worth individuals", "People with large portfolios who ask about wealth preservation, estate planning, trusts and private markets.", "high net worth estate trust"),
)

PROMPT = """You find content ideas for Wasat, a halal investing app in the US. Below are posts and pages from forums and
Q&A sites about {topic}.

List the real questions people ask in them that this audience would ask:
{audience}: {description}

Only questions a person actually asks in a result, in its title or its text. Rewrite each as one clear question in plain
English, under 25 words, with no names, places or other personal details. Leave out questions that are not about
{topic}, questions this audience would not ask, and repeats of a question already listed.
Answer with only a JSON array, one item per question, no other text. Each item: {{"n": the number of the result that asks
it, "question": the question, "angle": one sentence on a post or short video that would answer it for this audience}}.
The angle is about what to explain, not about Wasat: never name a Wasat feature, tool, course or portfolio, since you
don't know which exist.
Answer [] when no result asks such a question.

{results}"""

QUESTION_START = re.compile(r"^(how|what|which|why|when|where|who|is|are|can|could|should|would|do|does|did|will|any)\b", re.I)


def ensure_audiences(session: Session) -> list[Audience]:
    """The audiences, in order. The first time there are none, the defaults are added."""
    audiences = list(session.exec(select(Audience).order_by(Audience.position, Audience.id)).all())
    if audiences or session.exec(select(ContentSearch)).first() is not None:
        return audiences
    for position, (name, description, keywords) in enumerate(DEFAULT_AUDIENCES):
        session.add(Audience(name=name, description=description, keywords=keywords, position=position))
    session.commit()
    return list(session.exec(select(Audience).order_by(Audience.position, Audience.id)).all())


def queries_for(topic: Topic, audience: Audience) -> list[str]:
    return [" ".join(part for part in (query, audience.keywords.strip()) if part) for query in topic.queries]


def search_pair(finder: Finder, topic: Topic, audience: Audience) -> list[SearchHit]:
    """Every search's results, each url once. One search failing skips it; only when every search fails does the pair fail."""
    seen: set[str] = set()
    hits: list[SearchHit] = []
    failed: Optional[Exception] = None
    for query in queries_for(topic, audience):
        try:
            found = finder.search(query, list(topic.domains), HITS_PER_QUERY)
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


def openable(url: str) -> bool:
    """A link a reader can open. Some search tools hand back their own relative redirect links ("/go/v1/..."), and demo
    data uses the reserved .invalid domain: a question tied to either can't be checked, so it isn't kept."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and not str(parts.hostname).endswith(".invalid")


def excerpt(hit: SearchHit) -> str:
    text = hit.text if len(hit.text.strip()) >= 200 or not hit.raw else hit.raw
    return " ".join(text.split())[:HIT_CHARS]


def clean_question(text: str) -> str:
    text = " ".join(text.split()).strip(" -–—:|")
    return text[:QUESTION_CHARS]


def read_questions(finder: Finder, topic: Topic, audience: Audience, hits: list[SearchHit]) -> list[dict[str, Any]]:
    """The questions the AI reads in the results, each tied to a result it really saw."""
    hits = hits[:AI_HITS]
    results = "\n\n".join(f"[{n}] {hit.title}\n{hit.url}\n{excerpt(hit)}" for n, hit in enumerate(hits, start=1))
    reply = finder.ask(PROMPT.format(topic=topic.label, audience=audience.name, description=audience.description or audience.name, results=results))
    try:
        rows = parse_rows(reply)
    except ValueError:
        return []
    found = []
    for row in rows:
        hit, question = cited(row, hits), clean_question(str(row.get("question", "")))
        if hit is None or len(question) < 10:
            continue
        found.append({"question": question if question.endswith("?") else f"{question}?", "angle": clean_question(str(row.get("angle", ""))), "hit": hit})
    return found


def keyword_questions(topic: Topic, hits: list[SearchHit]) -> list[dict[str, Any]]:
    """Without the AI: results whose title is a question about the topic, kept as the title says it."""
    found = []
    for hit in hits:
        title = re.sub(r"\s*[|:–—-]\s*(r/\w+|reddit|quora|bogleheads.*|stack exchange.*|islamqa.*)$", "", hit.title.strip(), flags=re.I)
        if not topic.words.search(f"{title} {hit.text}"):
            continue
        if "?" in title:
            question = title[: title.index("?") + 1]
        elif QUESTION_START.match(title):
            question = f"{title.rstrip('.!')}?"
        else:
            continue
        question = clean_question(question)
        if len(question) >= 10:
            found.append({"question": question, "angle": "", "hit": hit})
    return found


def question_key(audience: str, question: str) -> str:
    return f"{re.sub(r'[^a-z0-9]', '', audience.lower())}:{re.sub(r'[^a-z0-9]', '', question.lower())[:160]}"


def save_question(session: Session, search: ContentSearch, audience: Audience, topic: Topic, found: dict[str, Any], seen: set[int]) -> None:
    hit: SearchHit = found["hit"]
    key = question_key(audience.name, found["question"])
    question = session.exec(select(ContentQuestion).where(ContentQuestion.key == key)).first()
    if question is None:
        question = ContentQuestion(
            key=key, question=found["question"], angle=found["angle"], audience=audience.name, topic=topic.key,
            url=hit.url, source_title=hit.title[:200], posted=hit.published[:10], search_id=search.id,
        )
    elif question.id not in seen:
        question.seen += 1
        question.last_seen_at = utcnow()
        question.angle = question.angle or found["angle"]
    session.add(question)
    session.commit()
    session.refresh(question)
    if question.id is not None:
        seen.add(question.id)


def count_again(session: Session, audience: Audience, topic: Topic, hits: list[SearchHit], seen: set[int]) -> list[SearchHit]:
    """Results an earlier search already turned into questions for this audience and topic: those questions count again
    with no AI call, since reading the same page again gives the same questions. Returns the results left to read."""
    urls = [hit.url for hit in hits]
    earlier = session.exec(
        select(ContentQuestion).where(
            ContentQuestion.audience == audience.name, ContentQuestion.topic == topic.key, ContentQuestion.url.in_(urls)
        )
    ).all()
    read: set[str] = set()
    for question in earlier:
        read.add(question.url)
        if question.id is not None and question.id not in seen:
            question.seen += 1
            question.last_seen_at = utcnow()
            seen.add(question.id)
            session.add(question)
    session.commit()
    return [hit for hit in hits if hit.url not in read]


def run_content_search(
    session: Session, finder: Finder, search: ContentSearch, should_stop: Callable[[], bool] = lambda: False
) -> ContentSearch:
    ids = [int(part) for part in search.audiences.split(",") if part.strip().isdigit()]
    audiences = [audience for audience in ensure_audiences(session) if audience.id in ids]
    topics = [TOPICS[key] for key in search.topics.split(",") if key in TOPICS]
    seen: set[int] = set()
    searched: dict[tuple[Optional[int], str], tuple[list[SearchHit], list[SearchHit]]] = {}

    def read(pair: tuple[Audience, Topic], ai: bool) -> Outcome:
        audience, topic = pair
        if (audience.id, topic.label) not in searched:  # a step read again without the AI searches and counts once
            hits = search_pair(finder, topic, audience)
            searched[(audience.id, topic.label)] = (hits, count_again(session, audience, topic, hits, seen))
        hits, unread = searched[(audience.id, topic.label)]
        if not unread:
            return "read"
        questions = read_questions(finder, topic, audience, unread) if ai else keyword_questions(topic, hits)
        for found in questions:
            save_question(session, search, audience, topic, found, seen)
        return "read" if ai else "keywords"

    plan = Plan(
        steps=[Step((audience, topic), f"{audience.name} ({topic.label})") for audience in audiences for topic in topics],
        read=read,
        noun=Noun("audience and topic", "audiences and topics"),
        finder=finder,
        keyword_rule="only results whose title is a question are kept, as written, with no content idea.",
    )
    return search_job.run(session, search, plan, should_stop)
