"""The LinkedIn finder: people who post or comment in public about AI agents, automating their own work, the automation
tools they use or running AI in their own house, so the team can write to them; the agencies and consultants who build
automations for others, as possible partners; and, for the Starter Pack finder, independent experts who say they want
AI to take over part of their own work (gtm/ICP.md "Starter Pack fit").

A lead is what someone said, never who they are: the finder searches public posts for each topic's words, and the
comments under popular posts about AI agents, and keeps the person who wrote one, with their words as the reason.
Nothing it finds is sent to an AI: keyword rules decide. gtm/RULES.md's LinkedIn exception holds: it only finds people,
nothing is ever sent from here, and a person writes each first message by hand, to US people only.

Someone whose headline says they build automations for others (an agency, an automation consultant) is kept as a
partner on a board of their own; an independent expert found on a Starter Pack topic is kept as a Starter Pack prospect.

The posts and comments come from HarvestAPI's LinkedIn Post Search actor
(https://apify.com/harvestapi/linkedin-post-search), run with the team's own Apify token: no LinkedIn account or
cookies. Apify bills per post and per comment (COST_PER_ITEM when this was written), so each topic is capped: at most
`max_posts` posts per query from the last three months, and MAX_COMMENTS comments per post where comments are read.

The people searches find people by the words on their profile instead of a post (Data Slayer's LinkedIn People Search),
in the United States only, capped at PEOPLE_PER_RUN people a run.
"""

import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Literal, Optional

import httpx
from sqlmodel import Session, select

from . import search_job, usage
from .agents.apify_reddit import API, DONE, MAX_CHECKS, WAIT_SECONDS, ApifyError, run_cost
from .agents.retry import StopRequested
from .freshness import aware
from .models import LinkedInLead, LinkedInSearch, utcnow
from .search_job import Noun, Outcome, Plan, Step
from .settings import read

ACTOR = "harvestapi~linkedin-post-search"
COMPANY_ACTOR = "harvestapi~linkedin-company-posts"  # a page's own posts, with who liked them
PAGE_POSTS = 10  # per page, the newest
MAX_LIKES = 30  # per post
POSTS_PER_QUERY = 100  # newest first, from the last three months
POPULAR_POSTS = 15  # per query, the most relevant, when their comments are read
MAX_COMMENTS = 30  # per post
COST_PER_ITEM = 0.002  # dollars per post or comment, Apify's price for this actor when this was written
# People searches: found by their profile, not a post. Prices are Apify's when this was written, per person returned.
ICP_ACTOR = "data-slayer~linkedin-people-search"  # people by the words on their profile
ICP_PRICE = 0.004
PEOPLE_LOCATION = "United States"  # gtm/RULES.md: first messages to US people only
PEOPLE_PER_RUN = 100
STATUSES = ("new", "interested", "contacted", "talking", "client", "not_for_us")
KINDS = ("lead", "partner", "starter")
Kind = Literal["lead", "partner", "starter"]

# Someone who works at a competitor (or at Hyko) posts about it for work: neither a lead nor a partner. "| n8n expert"
# is a builder on the tool, not its staff (BUILDER).
COMPETITOR_NAMES = ("n8n", "zapier", "make", "make.com", "lindy", "relevance ai", "gumloop", "mindstudio", "dust", "sim ai",
                    "vellum", "stack ai", "botpress", "activepieces", "hyko", "bigmama", "big mama")
AT_COMPETITOR = re.compile(r"(?:\bat\b|@|\|)\s*(?:" + "|".join(re.escape(name) for name in COMPETITOR_NAMES) + r")\b"
                           r"(?!\s+(?:expert|partner|certified|consultant|developer))", re.IGNORECASE)
# A headline that says someone builds automations or AI agents for others: a possible partner (an agency, an integrator).
BUILDER = re.compile(
    r"agency|agence|integrator|automation (consultant|expert|specialist|engineer|architect|developer|partner)|"
    r"no-?code (developer|builder|expert|agency)|low-?code|workflow automation|\bai (agency|consultant|automation|solutions)|"
    r"(n8n|zapier|make|airtable) (expert|partner|certified|consultant|developer)|automation agency|rpa",
    re.IGNORECASE,
)
# A headline that says someone works for themselves: the Starter Pack's people.
INDEPENDENT = re.compile(
    r"independent|freelanc|self-employed|fractional|interim|solopreneur|consultant|advisor|adviser|founder of (a )?(small|solo)|"
    r"\bsolo\b|portage|indépendant|independant",
    re.IGNORECASE,
)
# People who write posts on any topic to be noticed: neither a lead nor a partner.
NOT_A_LEAD = re.compile(r"\bcoach|\bseo\b|copywrit|ghostwrit|recruit|talent acquisition|\bstudent\b|influencer", re.IGNORECASE)
ENGLISH = frozenset("the and to of a in is my for it you i that with on this what your are be have was not do how but".split())
MIN_COMMENT_WORDS = 5  # "Congratulations!" says nothing
AGENT_WORDS = ("ai agent", "agentic", "ai assistant", "no-code ai", "no code ai", "nocode ai", "llm agent", "ai workflow",
               "ai automation", "automate", "automating", "automation")
# Someone talking about their own work, not selling: what makes a post a lead's.
OWN_WORK = ("my team", "our team", "i spend", "we spend", "i spent", "we spent", "hours a week", "hours every", "my job",
            "my work", "my business", "our business", "my clients", "our clients", "manually", "by hand", "every week",
            "every day", "every month", "we use", "i use", "anyone", "how do you", "looking for", "help me", "recommend")
TOOL_WORDS = ("n8n", "zapier", "make.com", "lindy", "relevance ai", "gumloop", "copilot studio", "power automate")
TOOL_TROUBLE = ("problem", "struggl", "frustrat", "expensive", "price", "pricing", "alternative", "switch", "broke",
                "broken", "error", "fail", "limit", "complicated", "learning curve", "help", "anyone", "how do")
SOVEREIGN_WORDS = ("self-host", "self host", "on-prem", "on prem", "air-gapped", "air gapped", "sovereign", "data residency",
                   "private llm", "private ai", "gdpr", "our own infrastructure", "own servers")
AI_WORDS = ("ai", "llm", "genai", "generative", "agent", "model", "chatgpt", "copilot")
# Automation platforms on LinkedIn. Their posts get likes far more than comments, so those who like a post about
# automation or AI agents are kept: they follow the topic. Their staff are dropped with the competitors.
AUTOMATION_PAGES = tuple(
    f"https://www.linkedin.com/company/{page}"
    for page in ("n8n", "zapier", "itsmaker", "lindyai", "relevanceai", "gumloop")
)

Fetch = Callable[[dict], list[dict]]


PARTNER_PITCH_TEXT = ("Hyko.ai is a no-code AI agent builder, and we're looking for agencies and consultants who build "
                      "automations for their clients to work with.")
STARTER_PITCH_TEXT = ("Hyko's Starter Pack is a 6-month guided cohort, at most 10 people, where experts build their own AI "
                      "agents without code. I thought of you when I read your post.")


@dataclass(frozen=True)
class Topic:
    key: str
    label: str
    queries: tuple[str, ...]  # what is typed in LinkedIn's search
    words: tuple[str, ...]  # a post must say one of these itself: the search is loose
    reason: str  # why someone found on this topic is worth a message
    opener: str  # how a first message starts: what they said
    pitch: str  # the line about Hyko a first message carries
    also: tuple[str, ...] = ()  # and, when set, one of these too
    partners: bool = False  # automation builders found here are kept as partners
    comments: bool = False  # the people kept are those commenting on the posts, not those who wrote them
    max_posts: int = POSTS_PER_QUERY
    pages: tuple[str, ...] = ()  # when set, the people kept are those who liked these pages' posts
    people: str = ""  # a people search, kept for their profile: "profile_words"
    partners_only: bool = False  # everyone kept builds automations for others: a partner, never a lead
    starter: bool = False  # a Starter Pack finder topic: independent experts are kept as Starter Pack prospects
    price: float = COST_PER_ITEM  # dollars per item Apify returns


TOPICS: dict[str, Topic] = {
    topic.key: topic
    for topic in (
        Topic(
            key="agents",
            label="AI agents for their own work",
            queries=("AI agents for my business", "building AI agents no code", "automate my work with AI", "agentic AI workflow"),
            words=AGENT_WORDS,
            also=OWN_WORK,
            partners=True,
            reason="Asked in public how to put AI agents to work in their own job or team: the problem Hyko is built for.",
            opener="I saw your post about putting AI agents to work.",
            pitch="Hyko.ai lets you teach an agent a task in plain language, without code, and you approve before anything sends.",
        ),
        Topic(
            key="repetitive",
            label="Repetitive work they want gone",
            queries=("manual data entry every week", "repetitive tasks automate", "too much time on reports", "invoice reconciliation manual"),
            words=("manual", "manually", "repetitive", "copy paste", "copy-paste", "data entry", "reconcil", "by hand", "spreadsheet"),
            also=("automat", "ai", "chatgpt", "agent", "tool"),
            reason="Says a repetitive task eats their week and wants it automated: a first agent to build.",
            opener="I saw your post about the time that repetitive work takes.",
            pitch="Hyko.ai is a no-code AI agent builder: you show an agent the task once, in plain language, and it does it after.",
        ),
        Topic(
            key="comments",
            label="Comments on AI agent posts",
            queries=("AI agents", "no-code AI agents", "agentic AI", "AI automation for business"),
            words=AGENT_WORDS,  # the post commented on must say one
            partners=True,
            comments=True,
            max_posts=POPULAR_POSTS,
            reason="Joined a conversation about AI agents: interested enough to comment.",
            opener="I saw your comment on a post about AI agents.",
            pitch="We're building Hyko.ai, a no-code AI agent builder, and I'd love to hear what you'd want an agent to do for you.",
        ),
        Topic(
            key="tools",
            label="Trouble with automation tools",
            queries=("n8n", "Zapier", "Make.com automation", "Lindy AI", "Power Automate"),
            words=TOOL_WORDS,
            also=TOOL_TROUBLE,
            partners=True,
            reason="Weighs or struggles with an automation tool: compares options, open to another way.",
            opener="I saw your post about automation tools.",
            pitch="Hyko.ai takes a different approach: you teach an agent in plain language, and it gets its own browser for the steps no integration covers.",
        ),
        Topic(
            key="likes",
            label="Liked posts from automation platforms",
            queries=(),
            pages=AUTOMATION_PAGES,
            words=AGENT_WORDS,  # the post liked must say one
            partners=True,
            max_posts=PAGE_POSTS,
            reason="Liked a post about automation or AI agents from a platform in the field: follows the topic.",
            opener="I see you follow AI automation here on LinkedIn.",
            pitch="We're building Hyko.ai, a no-code AI agent builder, and I'd love to hear what you'd want an agent to do for you.",
        ),
        Topic(
            key="sovereignty",
            label="AI in their own house",
            queries=("self-hosted AI", "on-premise LLM", "AI data sovereignty", "private AI enterprise"),
            words=SOVEREIGN_WORDS,
            also=AI_WORDS,
            reason="Wants AI that runs in their own infrastructure: Hyko can be self-hosted, on-prem or air-gapped.",
            opener="I saw your post about running AI in your own infrastructure.",
            pitch="Hyko.ai can be self-hosted on your cloud, your VPC, on-prem or air-gapped, with models from several providers.",
        ),
        Topic(
            key="ops_leaders",
            label="Operations and finance leaders working on automation",
            queries=("head of operations automation", "revops automation", "finance automation CFO", "CIO generative AI"),
            words=(),
            people="profile_words",
            price=ICP_PRICE,
            reason="Leads operations, finance or IT and says automation or AI is part of the job, by their own profile.",
            opener="I came across your work on automation.",
            pitch="Hyko.ai is a no-code AI agent builder: teams teach agents their own tasks, and approve before anything sends.",
        ),
        Topic(
            key="builders",
            label="Automation agencies and consultants",
            queries=("AI automation agency", "no-code automation consultant", "AI agents consultant"),
            words=(),
            people="profile_words",
            partners_only=True,
            price=ICP_PRICE,
            reason="Builds automations or AI agents for clients, by their own profile: a possible partner.",
            opener="I came across your work building automations for clients.",
            pitch=PARTNER_PITCH_TEXT,
        ),
        Topic(
            key="starter_posts",
            label="Starter Pack: independent experts using AI",
            queries=("freelance consultant AI agents", "independent consultant automate my work", "fractional CFO AI",
                     "fractional COO automation", "solopreneur AI workflow"),
            words=("ai", "agent", "automat", "chatgpt", "gpt", "claude", "copilot"),
            also=("freelance", "independent", "consultant", "fractional", "solopreneur", "my clients", "my business", "my practice"),
            starter=True,
            reason="An independent expert who wants AI to take over part of their own work: who the Starter Pack is for.",
            opener="I saw your post about using AI in your own practice.",
            pitch=STARTER_PITCH_TEXT,
        ),
        Topic(
            key="starter_people",
            label="Starter Pack: independent experts",
            queries=("independent consultant", "freelance consultant", "fractional CFO", "fractional COO", "interim manager"),
            words=(),
            people="profile_words",
            starter=True,
            price=ICP_PRICE,
            reason="Works as an independent expert, by their own profile: who the Starter Pack is for.",
            opener="I came across your work as an independent expert.",
            pitch=STARTER_PITCH_TEXT,
        ),
    )
}
PARTNER_REASON = "Builds automations for others: a possible partner, or a co-host for a webinar on AI agents."
PARTNER_PITCH = PARTNER_PITCH_TEXT


def says(text: str, words: tuple[str, ...]) -> bool:
    """A word starts a word in the text; a short one ("ai", "gpt") must be the whole word, not the start of "aim"."""
    return any(re.search(rf"\b{re.escape(word)}" + (r"\b" if len(word) <= 3 else ""), text) for word in words)


def on_topic(text: str, topic: Topic) -> bool:
    lowered = text.lower()
    return says(lowered, topic.words) and (not topic.also or says(lowered, topic.also))


def word_count(text: str) -> int:
    return len(re.findall(r"[^\W\d_]+", text))


def in_english(text: str) -> bool:
    """Most English posts use a common little word every dozen words or so; other languages almost never do. A post
    under six words is too short to tell, and is kept."""
    words = re.findall(r"[^\W\d_]+", text.lower())  # words in any script
    return len(words) < 6 or sum(word in ENGLISH for word in words) >= max(1, len(words) // 12)


def kind_of(headline: str, topic: Topic) -> Optional[Kind]:
    """Who wrote words already found on topic: a lead, a possible partner, a Starter Pack prospect, or neither."""
    if AT_COMPETITOR.search(headline):
        return None
    if BUILDER.search(headline):
        return "partner" if topic.partners or topic.partners_only else None
    if topic.partners_only:
        return None
    if topic.starter:
        return "starter" if INDEPENDENT.search(headline) else None
    if NOT_A_LEAD.search(headline):
        return None
    return "lead"


def said_enough(text: str, topic: Topic) -> bool:
    """A post must be on topic; a comment, under a post that is, must say something."""
    if not in_english(text):
        return False
    if topic.pages:
        return True  # a like says nothing: the post liked must be on topic
    return word_count(text) >= MIN_COMMENT_WORDS if topic.comments else on_topic(text, topic)


def actor_inputs(topic: Topic) -> list[dict]:
    """What a topic asks Apify for: one run, or one per profile search a people topic makes."""
    if topic.people == "profile_words":
        return [{"keywords": words, "location": [PEOPLE_LOCATION], "max_results": PEOPLE_PER_RUN} for words in topic.queries]
    return [actor_input(topic)]


def actor_input(topic: Topic) -> dict:
    if topic.pages:
        since = (utcnow() - timedelta(days=90)).date().isoformat()
        return {"targetUrls": list(topic.pages), "maxPosts": topic.max_posts, "postedLimitDate": since, "includeReposts": False,
                "scrapeReactions": True, "maxReactions": MAX_LIKES}
    asked: dict[str, Any] = {
        "searchQueries": list(topic.queries), "maxPosts": topic.max_posts, "postedLimit": "3months",
        "sortBy": "relevance" if topic.comments else "date",  # comments: the posts most people saw
    }
    if topic.comments:
        asked.update(scrapeComments=True, maxComments=MAX_COMMENTS, postNestedComments=False)
    return asked


def actor_name(asked: dict) -> str:
    """Which actor an input is for: pages by the company posts actor, people by the profile search, posts by the post search."""
    if "max_results" in asked:
        return ICP_ACTOR
    return COMPANY_ACTOR if "targetUrls" in asked else ACTOR


def most_items(topic: Topic) -> int:
    if topic.people:
        return len(topic.queries) * PEOPLE_PER_RUN
    if topic.pages:
        return len(topic.pages) * topic.max_posts * (1 + MAX_LIKES)
    per_post = 1 + (MAX_COMMENTS if topic.comments else 0)
    return len(topic.queries) * topic.max_posts * per_post


def estimated_cost(topics: list[Topic]) -> float:
    """The most a search can cost on Apify, in dollars: every query returning its full count of posts and comments."""
    return round(sum(most_items(topic) * topic.price for topic in topics), 2)


def when_of(value: Any) -> Optional[datetime]:
    try:
        return aware(datetime.fromisoformat(str(value).replace("Z", "+00:00"))) if value else None
    except ValueError:
        return None


def posted(record: dict) -> Optional[datetime]:
    if isinstance(record.get("postedAt"), dict):
        return when_of(record["postedAt"].get("date"))
    return when_of(record.get("createdAt"))


def profile_of(person: dict) -> str:
    ident = str(person.get("publicIdentifier") or "").strip()
    if ident:
        return f"https://www.linkedin.com/in/{ident}"
    return str(person.get("linkedinUrl") or person.get("profile_url") or person.get("profileUrl") or "").split("?")[0].rstrip("/")


def found(person: dict, headline: str, kind: Kind, post_url: str, text: str, when: Optional[datetime]) -> dict[str, Any]:
    return {
        "profile_url": profile_of(person), "name": str(person.get("name") or "").strip()[:120], "headline": headline[:300],
        "kind": kind, "post_url": post_url.split("?")[0], "post_text": text[:1200], "posted_at": when,
    }


def from_posts(records: list[dict], topic: Topic) -> list[dict[str, Any]]:
    people = []
    for record in records:
        author = record.get("author")
        text = str(record.get("content") or "").strip()
        if record.get("type", "post") != "post" or not isinstance(author, dict) or author.get("type") != "profile" or not text:
            continue
        headline = str(author.get("info") or "").strip()
        kind = kind_of(headline, topic) if said_enough(text, topic) else None
        if kind:
            people.append(found(author, headline, kind, str(record.get("linkedinUrl") or ""), text, posted(record)))
    return people


def from_comments(records: list[dict], topic: Topic) -> list[dict[str, Any]]:
    """Those who commented under a post on the topic, with their comment; never the post's own author answering."""
    posts = {str(record.get("id")): record for record in records if record.get("type", "post") == "post"}
    people = []
    for record in records:
        person = record.get("actor")
        text = str(record.get("commentary") or "").strip()
        parent = posts.get(str(record.get("postId")))
        if record.get("type") != "comment" or not isinstance(person, dict) or person.get("author") or parent is None:
            continue
        if not says(str(parent.get("content") or "").lower(), topic.words) or not said_enough(text, topic):
            continue
        headline = str(person.get("position") or person.get("info") or "").strip()
        kind = kind_of(headline, topic)
        if kind:
            people.append(found(person, headline, kind, str(parent.get("linkedinUrl") or ""), text, posted(record)))
    return people


def from_likes(records: list[dict], topic: Topic) -> list[dict[str, Any]]:
    """Those who liked a page's post about automation or AI agents, with that post. Likes come nested in their post, or as records of
    their own carrying the post's id."""
    posts = [record for record in records if record.get("type", "post") == "post" and "reactionType" not in record]
    loose: dict[str, list[dict]] = {}
    for record in records:
        if "reactionType" in record:
            loose.setdefault(str(record.get("postId")), []).append(record)
    people = []
    for post in posts:
        text = str(post.get("content") or "").strip()
        if not text or not says(text.lower(), topic.words):
            continue
        nested = post.get("reactions") if isinstance(post.get("reactions"), list) else []
        for like in [*nested, *loose.get(str(post.get("id")), [])]:
            person = like.get("actor") if isinstance(like, dict) else None
            if not isinstance(person, dict) or person.get("type", "profile") != "profile":
                continue
            headline = str(person.get("position") or person.get("info") or "").strip()
            kind = kind_of(headline, topic)
            if kind:
                people.append(found(person, headline, kind, str(post.get("linkedinUrl") or ""), text, posted(post)))
    return people


def full_name(person: dict) -> str:
    named = " ".join(str(person.get(part) or "").strip() for part in ("firstName", "lastName")).strip()
    return named or str(person.get("full_name") or person.get("name") or "").strip()


def headline_of(person: dict) -> str:
    """A profile's headline, or its role and company when the actor gives those instead."""
    title, company = str(person.get("title") or "").strip(), str(person.get("company") or "").strip()
    return str(person.get("headline") or "").strip() or (f"{title} at {company}" if title and company else title or company)


def from_profiles(records: list[dict], topic: Topic) -> list[dict[str, Any]]:
    """People found by their profile: kept with their headline, the profile being what shows why they're worth a message."""
    people = []
    for record in records:
        headline = headline_of(record)
        kind = kind_of(headline, topic)
        if topic.starter and kind is None and not AT_COMPETITOR.search(headline) and not BUILDER.search(headline):
            kind = "starter"  # found for their profile's own words, which said they work as an independent expert
        if kind:
            people.append(found({**record, "name": full_name(record)}, headline, kind, "", headline, None))
    return people


def leads_from(records: list[dict], topic: Topic) -> list[dict[str, Any]]:
    """The people the topic keeps (leads, partners, Starter Pack prospects): one each, with their newest words. Company
    pages and people at a competitor are left out."""
    people: dict[str, dict[str, Any]] = {}
    if topic.people:
        kept = from_profiles(records, topic)
    else:
        kept = (from_likes if topic.pages else from_comments if topic.comments else from_posts)(records, topic)
    for person in kept:
        if not person["profile_url"]:
            continue
        current = people.get(person["profile_url"])
        if current is None or (person["posted_at"] and (current["posted_at"] is None or person["posted_at"] > current["posted_at"])):
            people[person["profile_url"]] = person
    return list(people.values())


PEOPLE_LIMITS = ("max_results",)  # how the people actor's input caps the people it returns
PEOPLE_PRICES = {ICP_ACTOR: ICP_PRICE}


def run_limits(actor_input: dict) -> Optional[dict]:
    """What Apify is told a people run may bill for: its most people, and those people at their price in dollars. These
    actors bill per event, which only the dollar cap holds to; a post search bills comments too, so it gets neither."""
    most = next((actor_input[key] for key in PEOPLE_LIMITS if key in actor_input), None)
    if most is None:
        return None
    dollars = most * PEOPLE_PRICES[actor_name(actor_input)]
    # Rounded up to the cent, so the cap never falls below what the search's estimate allows; never a $0 cap.
    return {"maxItems": most, "maxTotalChargeUsd": max(0.01, math.ceil(round(dollars * 100, 6)) / 100)}


def apify_fetch(token: str, http: Optional[httpx.Client] = None, pause: Callable[[float], None] = time.sleep) -> Fetch:
    """Starts the actor, checks on it until it finishes, then reads what it found. A run that takes too long is stopped,
    and what it found by then is kept: it is already paid for. The token goes in a header, never in the address."""
    client = http or httpx.Client(timeout=WAIT_SECONDS + 30)
    headers = {"Authorization": f"Bearer {token}"}

    def call(method: str, path: str, **kwargs: Any) -> httpx.Response:
        response = client.request(method, f"{API}{path}", headers=headers, timeout=WAIT_SECONDS + 30, **kwargs)
        if response.status_code == 401:
            raise ApifyError("Apify refused the token. Check the Apify token in Settings.")
        if response.status_code in (402, 403):  # Apify answers 403 once the account's monthly limit is reached
            raise ApifyError("Apify refused the run: the account's monthly credit is likely used up. Add credit or raise the limit on Apify, or wait for next month's.")
        if response.status_code >= 400:
            raise ApifyError(f"Apify answered {response.status_code}.")
        return response

    def data(response: httpx.Response) -> dict:
        body = response.json()
        run = body.get("data") if isinstance(body, dict) else None
        if not isinstance(run, dict) or not run.get("id"):
            raise ApifyError("Apify sent back a run it couldn't describe.")
        return run

    def fetch(actor_input: dict) -> list[dict]:
        run = data(call("POST", f"/acts/{actor_name(actor_input)}/runs", json=actor_input, params=run_limits(actor_input)))
        for _ in range(MAX_CHECKS):
            if run.get("status") in DONE:
                break
            run = data(call("GET", f"/actor-runs/{run['id']}", params={"waitForFinish": WAIT_SECONDS}))
        else:
            call("POST", f"/actor-runs/{run['id']}/abort")
            pause(2)
        items = call("GET", f"/datasets/{run.get('defaultDatasetId')}/items", params={"clean": "true"}).json()
        found = [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
        usage.record("apify", len(found), run_cost(run))  # the API costs card in Settings counts it with Reddit's runs
        return found

    return fetch


def default_fetch(session: Session) -> Optional[Fetch]:
    """None until an Apify token is set, in Settings or as APIFY_API_TOKEN."""
    token = read(session).apify_api_token.get_secret_value()
    return apify_fetch(token) if token else None


NO_TOKEN = "Add your Apify token in GTM OS (Settings → Integrations → Research agents) first: the LinkedIn finder reads posts through Apify."


def plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


@dataclass
class Reader:
    """Counts what Apify returned, for the note: it is what the search cost."""

    posts: int = 0
    comments: int = 0
    people: int = 0  # found by a people search
    people_cost: float = 0.0
    leads: int = 0
    partners: int = 0
    starters: int = 0
    errors: list[str] = field(default_factory=list)

    def count(self, records: list[dict], topic: Optional[Topic] = None) -> None:
        """Apify bills each post, comment and like once, and each person a people search returns. Likes come as records
        of their own, or only nested in their post."""
        if topic is not None and topic.people:
            self.people += len(records)
            self.people_cost += len(records) * topic.price
            return
        posts = [record for record in records if record.get("type", "post") == "post" and "reactionType" not in record]
        others = len(records) - len(posts)
        if not any("reactionType" in record for record in records):
            others += sum(len(post["reactions"]) for post in posts if isinstance(post.get("reactions"), list))
        self.posts += len(posts)
        self.comments += others

    @property
    def notes(self) -> list[str]:
        did = []
        if self.posts or self.comments:
            did.append("read " + plural(self.posts, "post", "posts") + (f" and {self.comments} comments and likes" if self.comments else ""))
        if self.people:
            did.append("found " + plural(self.people, "person", "people"))
        cost = (self.posts + self.comments) * COST_PER_ITEM + self.people_cost
        found = [plural(self.leads, "lead", "leads"), plural(self.partners, "possible partner", "possible partners")]
        if self.starters:
            found.append(plural(self.starters, "Starter Pack prospect", "Starter Pack prospects"))
        kept = ", ".join(found[:-1]) + " and " + found[-1] + " kept"
        said = [f"Apify {' and '.join(did)}, about ${cost:.2f}: {kept}."] if did else []
        return [*said, *dict.fromkeys(self.errors)]


def save_lead(session: Session, search: LinkedInSearch, topic: Topic, person: dict[str, Any], seen: set[int]) -> bool:
    """New, or found again: counted once more per search, with the newer words, keeping its stage and its board. True
    the first time this search finds the person."""
    key = person["profile_url"].lower()
    lead = session.exec(select(LinkedInLead).where(LinkedInLead.key == key)).first()
    if lead is None:
        lead = LinkedInLead(key=key, topic=topic.key, search_id=search.id, **person)
    else:
        if lead.id not in seen:
            lead.seen += 1
            lead.last_seen_at = utcnow()
        newer = person["posted_at"] is not None and (lead.posted_at is None or aware(person["posted_at"]) > aware(lead.posted_at))
        if newer:
            lead.post_url, lead.post_text, lead.posted_at, lead.topic = person["post_url"], person["post_text"], person["posted_at"], topic.key
        lead.name, lead.headline = person["name"] or lead.name, person["headline"] or lead.headline
    session.add(lead)
    session.commit()
    session.refresh(lead)
    first = lead.id not in seen
    if lead.id is not None:
        seen.add(lead.id)
    return first


def recheck(session: Session, include_set_aside: bool = False) -> dict[str, int]:
    """Applies today's rules to the leads saved before them. A lead still in Found that the rules wouldn't keep is set
    aside; one from someone in finance moves to the partners board. With include_set_aside, leads in Not for us are
    looked at again too, and those the rules keep come back to Found: only for leads set aside by rules, not by hand."""
    stages = ("new", "not_for_us") if include_set_aside else ("new",)
    moved = {"set_aside": 0, "partners": 0, "back": 0}
    for lead in session.exec(select(LinkedInLead).where(LinkedInLead.kind == "lead", LinkedInLead.status.in_(stages))).all():
        topic = TOPICS.get(lead.topic)
        if topic is None or topic.people:  # a people search's leads were kept for their profile, not words to check again
            continue
        kind = kind_of(lead.headline, topic) if said_enough(lead.post_text, topic) else None
        if kind is None and lead.status == "new":
            lead.status = "not_for_us"
            moved["set_aside"] += 1
        elif kind == "partner":
            lead.kind, lead.status = "partner", "new"
            moved["partners"] += 1
        elif kind == "lead" and lead.status == "not_for_us":
            lead.status = "new"
            moved["back"] += 1
        session.add(lead)
    session.commit()
    return moved


def run_linkedin_search(session: Session, fetch: Fetch, search: LinkedInSearch, should_stop: Callable[[], bool] = lambda: False) -> LinkedInSearch:
    reader = Reader()
    seen: set[int] = set()
    def read_topic(key: str, _ai: bool) -> Outcome:  # no AI at all: the topic's words decide
        topic = TOPICS[key]
        for run_number, asked in enumerate(actor_inputs(topic)):
            first = run_number == 0  # the search checks for Stop before each topic's first run
            if not first and should_stop():  # each run is paid: Stop holds before the next one, not after the topic's last
                raise StopRequested
            records = fetch(asked)
            reader.count(records, topic)
            for person in leads_from(records, topic):
                if not save_lead(session, search, topic, person, seen):
                    continue  # one person found by two queries or topics is kept, and counted, once
                if person["kind"] == "partner":
                    reader.partners += 1
                elif person["kind"] == "starter":
                    reader.starters += 1
                else:
                    reader.leads += 1
        return "read"

    steps = [Step(key, TOPICS[key].label) for key in search.topics.split(",") if key in TOPICS]
    plan = Plan(
        steps=steps, read=read_topic, noun=Noun("topic", "topics"), finder=reader,
        failed=lambda _key, error: reader.errors.append(error),
    )
    return search_job.run(session, search, plan, should_stop)
