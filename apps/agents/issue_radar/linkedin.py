"""Agent 8, the LinkedIn finder: people who post or comment in public about halal or ethical investing, or about
rolling over a 401(k), so the team can write to them; and the professionals who post about it, as possible partners.

A lead is what someone said, never who they are: the finder searches public posts for each topic's words, and the
comments under popular posts about halal investing, and keeps the person who wrote one, with their words as the reason.
It never guesses anyone's religion or ethnicity, from a name or anything else, and keeps no field for either. Nothing it
finds is sent to an AI: keyword rules decide.

Someone whose headline says they work in finance (an advisor, an Islamic finance banker) posts for work: on the topics
where that helps, they are kept as a partner (a referral partner, a webinar co-host), on a board of their own.

The posts and comments come from HarvestAPI's LinkedIn Post Search actor
(https://apify.com/harvestapi/linkedin-post-search), run with the team's own Apify token: no LinkedIn account or
cookies. Apify bills per post and per comment (COST_PER_ITEM when this was written), so each topic is capped: at most
`max_posts` posts per query from the last three months, and MAX_COMMENTS comments per post where comments are read.

The people searches find people by their profile instead of a post, through three more actors: who started a new job in
the last 90 days (HarvestAPI's LinkedIn Profile Search), whose profile says they work in Islamic finance (Data Slayer's
LinkedIn People Search), and who graduated recently from the schools the team chose (Baldiga's LinkedIn Alumni Finder),
in any field or only in the Islam-related FIELDS the team ticked. A field is what a person published they studied; the
finder still keeps no field for religion or ethnicity and never guesses either. Each people search is capped at
PEOPLE_PER_RUN people a run.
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
from .settings import Settings, read

ACTOR = "harvestapi~linkedin-post-search"
COMPANY_ACTOR = "harvestapi~linkedin-company-posts"  # a page's own posts, with who liked them
PAGE_POSTS = 10  # per page, the newest
MAX_LIKES = 30  # per post
POSTS_PER_QUERY = 100  # newest first, from the last three months
POPULAR_POSTS = 15  # per query, the most relevant, when their comments are read
MAX_COMMENTS = 30  # per post
COST_PER_ITEM = 0.002  # dollars per post or comment, Apify's price for this actor when this was written
# People searches: found by their profile, not a post. Prices are Apify's when this was written, per person returned.
PROFILE_ACTOR = "harvestapi~linkedin-profile-search"  # filters LinkedIn's own people search, with "changed jobs in 90 days"
PROFILE_PRICE = 0.004  # $0.10 a search page of 25 short profiles
ICP_ACTOR = "data-slayer~linkedin-people-search"  # people by the words on their profile
ICP_PRICE = 0.004
ALUMNI_ACTOR = "baldiga~linkedin-alumni-finder"  # one school's graduates, by field of study and year
ALUMNI_PRICE = 0.0006
# The fields of study the graduates search can narrow to, ticked on the LinkedIn page; none ticked is every graduate.
# Each is asked for by its name, and a graduate's own field must match its pattern: the actor's filter is loose.
FIELDS = {
    "Islamic studies": r"islamic stud",
    "Islamic finance": r"islamic financ",
    "Islamic banking": r"islamic bank",
    "Islamic economics": r"islamic econ",
    "Shariah": r"shari|syari",  # and the Malaysian spelling
    "Islamic law": r"islamic law|fiqh|islamic jurisprudence",
    "Quranic studies": r"qur.?an|koran",
    "Hadith studies": r"hadith",
    "Islamic theology": r"islamic theolog|aqid|\bkalam\b",
    "Arabic and Islamic studies": r"arabic (and|&) islamic",  # not Arabic alone: a language degree
    "Middle Eastern and Islamic studies": r"middle east\w* (and|&) islamic",  # nor Middle Eastern studies alone
}
RECENT_YEARS = 2  # graduated this year or in the two before
GRADUATES_PER_RUN = 50
MAX_SCHOOLS = 10
PEOPLE_PER_RUN = 100
STATUSES = ("new", "interested", "contacted", "talking", "client", "not_for_us")
KINDS = ("lead", "partner")
Kind = Literal["lead", "partner"]

# People at a halal or robo investing firm post about it for work: they are the competition, neither leads nor partners.
COMPETITORS = ("wahed", "musaffa", "zoya", "sp funds", "amana", "betterment", "wealthfront", "sarwa", "wasat")
# A headline that says someone works in finance: they post about these topics for work. A possible partner.
FINANCE = re.compile(
    r"advis|wealth|financ|insurance|annuit|\bcfp\b|\bplanner|broker|registered rep|esg|sustainab|csrd|"
    r"retirement (specialist|plan|operations|income)|asset management|fund manager|portfolio manager|"
    r"help(ing)? (people|you|clients) (find|roll|invest|retire)|invest|islamic (finance|bank)|mutual fund",
    re.IGNORECASE,
)
# People who write posts on any topic to be noticed: neither a lead nor a partner.
NOT_A_LEAD = re.compile(r"coach|\bseo\b|marketing|marketer|content (creator|writer|strateg)|copywrit|consult", re.IGNORECASE)
ENGLISH = frozenset("the and to of a in is my for it you i that with on this what your are be have was not do how but".split())
STOCKS = ("stock", "portfolio", "invest", "divest", "shares", "401", "etf")
# ESG is mostly talked about by people who work in it: a lead talks about their own money.
OWN_MONEY = ("my portfolio", "my 401", "my retirement", "my investment", "my money", "my savings", "i invest", "investing my",
             "our portfolio", "our retirement", "our savings")
HALAL_WORDS = ("halal invest", "halal 401", "halal stock", "halal etf", "halal portfolio", "halal fund", "halal retirement",
               "shariah", "sharia", "islamic finance", "zakat", "riba")
# Faith words a general topic (a 401(k) rollover) needs too, so only posts where halal or Islamic investing comes up
# are kept: without them the topic is every retirement advisor's post.
FAITH_WORDS = ("halal", "shariah", "sharia", "islamic", "muslim", "zakat", "riba", "takaful", "deen")
APP_WORDS = ("wahed", "spus", "sp funds", "amana fund", "amana mutual", "musaffa", "zoya")
MIN_COMMENT_WORDS = 5  # "Congratulations!" says nothing
# Halal investing firms and creators on LinkedIn. Their own posts get likes far more than comments, so those who like a
# post about investing are kept. Their staff are dropped with the competitors, others in finance become partners.
HALAL_PAGES = tuple(
    f"https://www.linkedin.com/company/{page}"
    for page in ("wahedinvest", "zoya-finance", "musaffa", "azzad-asset-management", "spfundsonline",
                 "saturna-capital-corporation", "islamiclyapp", "manzilusa", "practical-islamic-finance")
)
COMPETITORS_TOO = ("azzad", "saturna", "amana", "islamicly", "manzil", "practical islamic finance")
# A page's post is about investing, not hiring or an award, when it says one of these.
INVESTING = HALAL_WORDS + APP_WORDS + ("invest", "401", "ira", "retirement", "portfolio", "stock", "etf", "fund", "wealth", "saving")

Fetch = Callable[[dict], list[dict]]


PARTNER_PITCH_TEXT = "Wasat is a halal investing app in the US, and we're looking for advisors and creators in this space to work with."


@dataclass(frozen=True)
class Topic:
    key: str
    label: str
    queries: tuple[str, ...]  # what is typed in LinkedIn's search
    words: tuple[str, ...]  # a post must say one of these itself: the search is loose
    reason: str  # why someone found on this topic is worth a message
    opener: str  # how a first message starts: what they said
    pitch: str  # the line about Wasat a first message carries
    also: tuple[str, ...] = ()  # and, when set, one of these too
    faith: tuple[str, ...] = ()  # and, when set, one of these as well: a general topic kept only where faith comes up
    partners: bool = False  # professionals found here are kept as partners
    comments: bool = False  # the people kept are those commenting on the posts, not those who wrote them
    max_posts: int = POSTS_PER_QUERY
    pages: tuple[str, ...] = ()  # when set, the people kept are those who liked these pages' posts
    people: str = ""  # a people search, kept for their profile: "job_change", "profile_words" or "graduates"
    partners_only: bool = False  # everyone kept works in the field: a partner, never a lead
    price: float = COST_PER_ITEM  # dollars per item Apify returns


TOPICS: dict[str, Topic] = {
    topic.key: topic
    for topic in (
        Topic(
            key="halal",
            label="Halal investing",
            queries=("halal investing", "shariah compliant investing", "halal 401k", "islamic finance investing", "zakat 401k"),
            words=HALAL_WORDS,
            partners=True,
            reason="Asked in public about investing in a halal way: the question Wasat answers.",
            opener="I saw your post about halal investing.",
            pitch="Wasat is a halal investing app in the US, built for people asking exactly this.",
        ),
        Topic(
            key="comments",
            label="Comments on halal investing posts",
            queries=("halal investing", "halal 401k", "shariah compliant investing", "Wahed Invest", "Zoya halal stocks", "Musaffa", "SP Funds"),
            words=HALAL_WORDS + APP_WORDS,  # the post commented on must say one
            partners=True,
            comments=True,
            max_posts=POPULAR_POSTS,
            reason="Joined a conversation about halal investing: interested enough to comment.",
            opener="I saw your comment on a post about halal investing.",
            pitch="Wasat is a halal investing app in the US, and I'd love to hear what you look for in one.",
        ),
        Topic(
            key="likes",
            label="Liked posts from halal investing firms",
            queries=(),
            pages=HALAL_PAGES,
            words=INVESTING,  # the post liked must say one
            partners=True,
            max_posts=PAGE_POSTS,
            reason="Liked a post about halal investing from a firm in the field: follows the topic, open to an app for it.",
            opener="I see you follow halal investing here on LinkedIn.",
            pitch="We're building Wasat, a halal investing app in the US, and I'd love to hear what you look for in one.",
        ),
        Topic(
            key="apps",
            label="Halal investing apps and funds",
            queries=("Wahed Invest", "SP Funds SPUS", "Amana Funds", "Musaffa", "Zoya halal stocks"),
            words=APP_WORDS,
            partners=True,
            reason="Already uses or weighs a halal investing app or fund: compares options, open to a better one.",
            opener="I saw your post about halal investing apps.",
            pitch="Wasat is a halal investing app in the US, and I'd love to hear what you look for in one.",
        ),
        Topic(
            key="esg",
            label="Ethical and ESG investing",
            queries=("ESG investing", "values-based investing", "socially responsible investing"),
            words=("esg", "values-based invest", "values based invest", "socially responsible invest"),
            also=OWN_MONEY,
            reason="Invests by values: Shariah screens leave out much of what ESG investors avoid.",
            opener="I saw your post about investing by your values.",
            pitch="Shariah-compliant investing leaves out alcohol, gambling and tobacco companies, which overlaps with what many ESG investors want.",
        ),
        Topic(
            key="avoid",
            label="Avoiding tobacco, alcohol or weapons stocks",
            queries=("divest tobacco stocks", "avoid alcohol stocks", "no weapons stocks portfolio", "sin stocks"),
            words=("tobacco stock", "tobacco compan", "alcohol stock", "alcohol compan", "weapons stock", "weapon stock",
                   "weapons maker", "weapons manufactur", "gambling stock", "gambling compan", "sin stock", "firearms compan",
                   "divest from"),
            also=STOCKS,
            reason="Wants a portfolio without tobacco, alcohol or weapons: a Shariah screen does that by design.",
            opener="I saw your post about keeping tobacco, alcohol and weapons out of your portfolio.",
            pitch="Shariah-compliant investing already leaves out alcohol, gambling and tobacco companies, so it may fit what you described.",
        ),
        Topic(
            key="rollover",
            label="401(k) rollover",
            queries=("401k rollover", "rolled over my 401k", "new job 401k", "old 401k"),
            words=("rollover", "roll over", "rolled over", "rolling over", "old 401", "previous employer"),
            also=("401", "ira", "retirement"),
            faith=FAITH_WORDS,
            partners=True,
            reason="Moving a 401(k) after a job change: the moment to choose where it is invested.",
            opener="I saw your post about rolling over a 401(k).",
            pitch="If you'd like the 401(k) invested in a Shariah-compliant way, Wasat may help.",
        ),
        Topic(
            key="changed_jobs",
            label="Changed jobs in the last 90 days",
            queries=(),
            words=(),
            people="job_change",
            price=PROFILE_PRICE,
            reason="Started a new job in the last 90 days: the old employer's 401(k) is waiting to be rolled over.",
            opener="Congratulations on the new job.",
            pitch="If you're deciding where your old 401(k) goes, Wasat may help you invest it in a Shariah-compliant way.",
        ),
        Topic(
            key="islamic_finance_pros",
            label="Islamic finance professionals",
            queries=("islamic finance", "halal investing", "shariah compliant"),  # words their profile says
            words=(),
            people="profile_words",
            partners_only=True,
            price=ICP_PRICE,
            reason="Works in Islamic finance in the US, by their own profile: a possible referral partner or webinar co-host.",
            opener="I came across your work in Islamic finance.",
            pitch=PARTNER_PITCH_TEXT,
        ),
        Topic(
            key="graduates",
            label="Recent graduates",
            queries=(),
            words=(),
            people="graduates",
            partners=True,
            price=ALUMNI_PRICE,
            reason="Graduated recently from a school you chose: starting a career, and choosing where to invest.",
            opener="Congratulations on graduating.",
            pitch="Wasat is a halal investing app in the US, and as you start your career I'd value your view on how it's designed to screen investments.",
        ),
    )
}
PARTNER_REASON = "Talks about this for work: a possible referral partner, or a co-host for a webinar on halal investing."
PARTNER_PITCH = PARTNER_PITCH_TEXT


def says(text: str, words: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(word)}", text) for word in words)


def on_topic(text: str, topic: Topic) -> bool:
    lowered = text.lower()
    return (says(lowered, topic.words) and (not topic.also or says(lowered, topic.also))
            and (not topic.faith or says(lowered, topic.faith)))


def word_count(text: str) -> int:
    return len(re.findall(r"[^\W\d_]+", text))


def in_english(text: str) -> bool:
    """Most English posts use a common little word every dozen words or so; other languages almost never do. A post
    under six words is too short to tell, and is kept."""
    words = re.findall(r"[^\W\d_]+", text.lower())  # words in any script
    return len(words) < 6 or sum(word in ENGLISH for word in words) >= max(1, len(words) // 12)


def kind_of(headline: str, topic: Topic) -> Optional[Kind]:
    """Who wrote words already found on topic: a lead, a possible partner, or neither."""
    if says(headline.lower(), COMPETITORS + COMPETITORS_TOO):
        return None
    if FINANCE.search(headline):
        return "partner" if topic.partners else None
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


NEEDS = {"graduates": ["schools"]}  # the boxes on the LinkedIn page a people search needs filled in


def listed(text: str) -> list[str]:
    """A setting typed as a list: comma or line separated, each once."""
    return list(dict.fromkeys(part.strip() for part in re.split(r"[,\n]", text) if part.strip()))


def schools_listed(text: str) -> list[str]:
    """The schools typed on the LinkedIn page: separated by semicolons or lines, since a school's name may hold a comma."""
    return list(dict.fromkeys(part.strip() for part in re.split(r"[;\n]", text) if part.strip()))


def fields_ticked(current: Settings) -> list[str]:
    """The fields of study ticked on the LinkedIn page, in FIELDS' order; a name it doesn't offer is left out."""
    ticked = set(listed(current.linkedin_fields))
    return [name for name in FIELDS if name in ticked]


def actor_inputs(topic: Topic, current: Optional[Settings] = None) -> list[dict]:
    """What a topic asks Apify for: one run, or one per search a people topic needs. The graduates search needs the
    schools typed on the LinkedIn page, and says so without them: one run per school, or per school and field ticked."""
    current = current or Settings()
    if topic.people == "graduates":
        schools = schools_listed(current.linkedin_schools)
        if not schools:
            raise ValueError("Type the schools to look in on the LinkedIn page first.")
        if len(schools) > MAX_SCHOOLS:
            raise ValueError(f"Type at most {MAX_SCHOOLS} schools on the LinkedIn page: {len(schools)} were typed.")
        since = utcnow().year - RECENT_YEARS
        asked = {"graduatedFromYear": since, "countryCode": "US", "maxResults": GRADUATES_PER_RUN}
        fields = fields_ticked(current)
        if not fields:
            return [{"school": school, **asked} for school in schools]
        return [{"school": school, "fieldOfStudy": name, **asked} for school in schools for name in fields]
    if topic.people == "job_change":
        return [{"profileScraperMode": "Short", "locations": ["United States"], "recentlyChangedJobs": True,
                 "maxItems": PEOPLE_PER_RUN, "takePages": PEOPLE_PER_RUN // 25}]
    if topic.people == "profile_words":
        return [{"keywords": words, "location": ["United States"], "max_results": PEOPLE_PER_RUN} for words in topic.queries]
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
    if "recentlyChangedJobs" in asked:
        return PROFILE_ACTOR
    if "max_results" in asked:
        return ICP_ACTOR
    if "school" in asked:
        return ALUMNI_ACTOR
    return COMPANY_ACTOR if "targetUrls" in asked else ACTOR


def most_items(topic: Topic) -> int:
    if topic.people:
        if topic.people == "graduates":  # at most every school, for every field ticked
            return MAX_SCHOOLS * len(FIELDS) * GRADUATES_PER_RUN
        runs = len(topic.queries) if topic.people == "profile_words" else 1
        return runs * PEOPLE_PER_RUN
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
    """Those who liked a page's post about investing, with that post. Likes come nested in their post, or as records of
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


def from_profiles(records: list[dict], topic: Topic, fields: Optional[list[str]] = None) -> list[dict[str, Any]]:
    """People found by their profile: kept with their headline, the profile being what shows why they're worth a message.
    A graduate is kept when their own field matches one of the fields ticked, or always when none is."""
    studied = re.compile("|".join(FIELDS[name] for name in fields), re.IGNORECASE) if fields else None
    people = []
    for record in records:
        headline = headline_of(record)
        text = headline
        at_competitor = says(headline.lower(), COMPETITORS + COMPETITORS_TOO)
        if topic.people == "graduates":
            study, school, year = (str(record.get(name) or "").strip() for name in ("fieldOfStudy", "school", "endYear"))
            if (studied and not studied.search(study)) or (year.isdigit() and int(year) > utcnow().year):
                continue  # not in a field ticked, or not graduated yet
            text = (f"Studied {study} at {school}" if study else f"Graduated from {school}") + (f", {year}." if year else ".")
            # Kept whatever their job, being found for their degree: a partner if they work in finance.
            kind: Optional[Kind] = None if at_competitor else "partner" if FINANCE.search(headline) else "lead"
        elif topic.partners_only:
            kind = None if at_competitor else "partner"
        else:
            kind = kind_of(headline, topic)
        if kind:
            people.append(found({**record, "name": full_name(record)}, headline, kind, "", text, None))
    return people


def leads_from(records: list[dict], topic: Topic, fields: Optional[list[str]] = None) -> list[dict[str, Any]]:
    """The people the topic keeps, leads and partners: one each, with their newest words. Company pages and people at a
    competitor are left out. `fields`: the graduates search's fields ticked."""
    people: dict[str, dict[str, Any]] = {}
    if topic.people:
        kept = from_profiles(records, topic, fields)
    else:
        kept = (from_likes if topic.pages else from_comments if topic.comments else from_posts)(records, topic)
    for person in kept:
        if not person["profile_url"]:
            continue
        current = people.get(person["profile_url"])
        if current is None or (person["posted_at"] and (current["posted_at"] is None or person["posted_at"] > current["posted_at"])):
            people[person["profile_url"]] = person
    return list(people.values())


PEOPLE_LIMITS = ("maxResults", "max_results", "maxItems")  # how each people actor's input caps the people it returns
PEOPLE_PRICES = {PROFILE_ACTOR: PROFILE_PRICE, ICP_ACTOR: ICP_PRICE, ALUMNI_ACTOR: ALUMNI_PRICE}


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


NO_TOKEN = "Add your Apify token in Settings first: the LinkedIn finder reads posts through Apify."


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
        kept = f"{plural(self.leads, 'lead', 'leads')} and {plural(self.partners, 'possible partner', 'possible partners')} kept"
        said = [f"Apify {' and '.join(did)}, about ${cost:.2f}: {kept}."] if did else []
        return [*said, *dict.fromkeys(self.errors)]


def save_lead(session: Session, search: LinkedInSearch, topic: Topic, person: dict[str, Any], seen: set[int]) -> None:
    """New, or found again: counted once more per search, with the newer words, keeping its stage and its board."""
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
    if lead.id is not None:
        seen.add(lead.id)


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
    current = read(session)

    fields = fields_ticked(current)

    def read_topic(key: str, _ai: bool) -> Outcome:  # no AI at all: the topic's words decide
        topic = TOPICS[key]
        for run_number, asked in enumerate(actor_inputs(topic, current)):
            first = run_number == 0  # the search checks for Stop before each topic's first run
            if not first and should_stop():  # each run is paid: Stop holds before the next one, not after the topic's last
                raise StopRequested
            records = fetch(asked)
            reader.count(records, topic)
            for person in leads_from(records, topic, fields):
                if person["kind"] == "partner":
                    reader.partners += 1
                else:
                    reader.leads += 1
                save_lead(session, search, topic, person, seen)
        return "read"

    steps = [Step(key, TOPICS[key].label) for key in search.topics.split(",") if key in TOPICS]
    plan = Plan(
        steps=steps, read=read_topic, noun=Noun("topic", "topics"), finder=reader,
        failed=lambda _key, error: reader.errors.append(error),
    )
    return search_job.run(session, search, plan, should_stop)
