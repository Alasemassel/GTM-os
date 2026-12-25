from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, Column, String, UniqueConstraint
from sqlmodel import Field, SQLModel

COLUMNS = ("inbox", "focus", "validated", "building", "solved", "dismissed", "competitor_solved")
TIDY_TRIGGER = "tidy"  # a run that searches nothing: it only regroups and tidies the issues
APP_STATUSES = ("tracked", "suggested", "ignored")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TrackedApp(SQLModel, table=True):
    __tablename__ = "app"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    name_key: str = Field(index=True, unique=True)
    aliases: str = "[]"
    status: str = "tracked"
    kind: str = Field(default="robo", sa_column=Column("kind", String, nullable=False, default="robo", server_default="robo"))
    starred: bool = Field(default=False, sa_column=Column("starred", Boolean, nullable=False, default=False, server_default="0"))
    # Where the app is listed. Empty: looked up by name on the next run, then saved here. Known competitors come pinned.
    ios_id: str = Field(default="", sa_column_kwargs={"server_default": ""})
    android_package: str = Field(default="", sa_column_kwargs={"server_default": ""})


class Issue(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    theme: str = ""
    column: str = Field(default="inbox", sa_column=Column("board_column", String, nullable=False, default="inbox"))
    hypothesis: str = ""  # no longer used; kept so existing databases, which have the column, still accept new rows
    created_at: datetime = Field(default_factory=utcnow)
    moved_at: datetime = Field(default_factory=utcnow)
    position: int = 0


class InterviewNote(SQLModel, table=True):
    __tablename__ = "interview_note"

    id: Optional[int] = Field(default=None, primary_key=True)
    issue_id: int = Field(foreign_key="issue.id", index=True)
    who: str
    date: str
    said: str
    pain: int = 3


class Run(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: Optional[datetime] = None
    trigger: str = "manual"
    status: str = "running"
    error: str = ""
    # Something the user should know that is not a failure, such as a switch of provider.
    note: str = Field(default="", sa_column_kwargs={"server_default": ""})


class SourceResult(SQLModel, table=True):
    __tablename__ = "source_result"

    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: int = Field(index=True)
    app_name: str
    source: str
    status: str
    count: int = 0
    error: str = ""


class Complaint(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    app_id: int = Field(index=True)
    source: str
    url: str = ""
    author_handle: str = ""
    posted_at: datetime
    found_at: datetime = Field(default_factory=utcnow, index=True)
    text: str
    summary: str = ""
    severity: int = 2
    run_id: int = 0
    issue_id: Optional[int] = Field(default=None, index=True)
    content_hash: str = Field(unique=True, index=True)


class Setting(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: str = ""


class StoreReview(SQLModel, table=True):
    """Every App Store and Google Play review read, whatever its rating: the base for rating stats and the CSV export.
    Reviews of 3 stars or fewer also become complaints."""

    __tablename__ = "store_review"
    __table_args__ = (UniqueConstraint("store", "app_id", "review_id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    store: str  # app_store | google_play
    review_id: str
    app_id: int = Field(index=True)
    country: str = ""
    rating: int = 0
    title: str = ""
    text: str = ""
    author: str = ""
    app_version: str = ""
    review_date: datetime = Field(index=True)
    thumbs_up: int = 0
    developer_reply: str = ""
    fetched_at: datetime = Field(default_factory=utcnow)


class Digest(SQLModel, table=True):
    """The model's summary of one competitor's recent reviews and complaints."""

    id: Optional[int] = Field(default=None, primary_key=True)
    app_id: int = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)
    days: int = 30
    text: str = ""


class ScreenRun(SQLModel, table=True):
    """Agent 2: one screen of the SPUS companies for deals with or in Israel between two dates."""

    __tablename__ = "screen_run"

    id: Optional[int] = Field(default=None, primary_key=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: Optional[datetime] = None
    date_from: date
    date_to: date
    status: str = "running"  # running, completed, partial (the AI ran out), stopped, failed
    total: int = 0
    done: int = 0
    note: str = ""
    error: str = ""


class ScreenCheck(SQLModel, table=True):
    """One company in one screen: done (searched and judged) or failed (its search failed)."""

    __tablename__ = "screen_check"

    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="screen_run.id", index=True)
    ticker: str
    name: str
    weight: float = 0.0
    status: str = "done"
    error: str = ""


class ScreenFinding(SQLModel, table=True):
    """A deal with or in Israel, with the page it was read on."""

    __tablename__ = "screen_finding"

    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="screen_run.id", index=True)
    ticker: str
    company: str
    kind: str  # government_military, operations, israeli_company, settlements
    deal_date: date
    summary: str
    url: str
    title: str = ""


class ScreenListing(SQLModel, table=True):
    """A company in a screen that a public list names for operations in Israel or in settlements. Lists are undated."""

    __tablename__ = "screen_listing"

    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="screen_run.id", index=True)
    ticker: str
    source: str  # the list's name
    kinds: str  # comma-separated: operations, settlements
    links: str  # newline-separated: the list's own sources
    url: str  # the company's entry in the list


class ConferenceSearch(SQLModel, table=True):
    """Agent 3: one search for conferences on Muslim startups and Islamic finance, in some countries, between two dates."""

    __tablename__ = "conference_search"

    id: Optional[int] = Field(default=None, primary_key=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: Optional[datetime] = None
    date_from: date
    date_to: date
    countries: str  # comma-separated
    status: str = "running"  # running, completed, partial (the AI ran out), stopped, failed
    total: int = 0  # countries to search
    done: int = 0
    note: str = ""
    error: str = ""


class Conference(SQLModel, table=True):
    """An event, kept across searches so its place on the events board stays put when it is found again."""

    __tablename__ = "conference"

    id: Optional[int] = Field(default=None, primary_key=True)
    key: str = Field(index=True, unique=True)  # its name reduced, plus its year
    name: str
    start_date: date
    end_date: Optional[date] = None
    date_exact: bool = True  # date_known == "day"; kept for tables made before date_known
    date_known: str = Field(default="day", sa_column_kwargs={"server_default": "day"})  # day, month, or year (not announced)
    city: str = ""
    country: str
    topic: str = ""
    summary: str = ""
    url: str
    stage: str = "found"  # found, interested, going, went, not_for_us
    found_at: datetime = Field(default_factory=utcnow)


class ConferenceFind(SQLModel, table=True):
    """Which search found which event."""

    __tablename__ = "conference_find"

    id: Optional[int] = Field(default=None, primary_key=True)
    search_id: int = Field(foreign_key="conference_search.id", index=True)
    conference_id: int = Field(foreign_key="conference.id", index=True)


class Audience(SQLModel, table=True):
    """Agent 4: a group of readers to find questions for. The user adds, renames and removes them."""

    __tablename__ = "content_audience"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    description: str = ""  # who they are, in a sentence: the AI uses it to judge whether a question is theirs
    keywords: str = ""  # words added to each search, such as "beginner first time"
    position: int = 0
    created_at: datetime = Field(default_factory=utcnow)


class ContentSearch(SQLModel, table=True):
    """Agent 4: one search for the questions some audiences ask about some topics."""

    __tablename__ = "content_search"

    id: Optional[int] = Field(default=None, primary_key=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: Optional[datetime] = None
    audiences: str  # comma-separated audience ids
    topics: str  # comma-separated topic keys
    status: str = "running"  # running, completed, stopped, failed
    total: int = 0  # audience and topic pairs to search
    done: int = 0
    note: str = ""
    error: str = ""


class ContentQuestion(SQLModel, table=True):
    """A question people ask, kept across searches: found again, it counts once more and keeps its status."""

    __tablename__ = "content_question"

    id: Optional[int] = Field(default=None, primary_key=True)
    key: str = Field(index=True, unique=True)  # the question reduced to letters and digits, with its audience
    question: str
    angle: str = ""  # a content idea that answers it
    audience: str  # the audience's name when it was found
    topic: str  # a topic key: islamic or us
    url: str
    source_title: str = ""
    posted: str = ""  # when the source says it was posted, as it says it
    seen: int = 1  # how many searches found it
    status: str = "new"  # new, saved, used, dismissed
    search_id: Optional[int] = Field(default=None, foreign_key="content_search.id", index=True)
    found_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)


class OutreachSearch(SQLModel, table=True):
    """Agents 5, 6 and 7: one search for Muslim Student Associations (kind "msa"), mosques ("mosque") or professional
    networks ("network") in some US states."""

    __tablename__ = "outreach_search"

    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str = Field(index=True)  # msa, mosque or network
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: Optional[datetime] = None
    states: str  # comma-separated two-letter codes
    status: str = "running"  # running, completed, stopped, failed
    total: int = 0  # states to search
    done: int = 0
    note: str = ""
    error: str = ""


class OutreachOrg(SQLModel, table=True):
    """An MSA or a mosque to reach out to, kept across searches: found again, it counts once more and keeps its status.
    Only what the organization publishes about itself: never a person's name, personal email or phone number."""

    __tablename__ = "outreach_org"

    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str = Field(index=True)  # msa, mosque or network
    key: str = Field(index=True, unique=True)  # kind, state and name reduced to letters and digits
    name: str
    school: str = ""  # the MSA's university, or a university near the mosque
    city: str = ""
    state: str  # two-letter code
    size: str = ""  # what the source says about how big or active it is
    fit: int = 0  # 1 to 5 from the AI; 0 when keyword rules found it
    why: str = ""
    contact: str = ""  # the organization's general email or contact page
    url: str
    source_title: str = ""
    seen: int = 1
    status: str = "new"  # new, interested, contacted, talking, partner, not_for_us
    search_id: Optional[int] = Field(default=None, foreign_key="outreach_search.id", index=True)
    found_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)


class ScreenRuling(SQLModel, table=True):
    """The Decisions page: what the team decided about a holding the screen flagged. Kept across screens."""

    __tablename__ = "screen_ruling"

    ticker: str = Field(primary_key=True)
    ruling: str  # exclude, watch, clear
    decided_at: datetime = Field(default_factory=utcnow)


class Draft(SQLModel, table=True):
    """A first draft the AI wrote from an item an agent found, which you then edit: a blog post or video script from a
    content idea, a brief from an issue, an email to an MSA or mosque, a plan for an event."""

    __tablename__ = "draft"

    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str = Field(index=True)  # content, issue, outreach, conference
    item_id: int = Field(index=True)
    format: str  # blog, video, brief, email, plan
    length: int = 0  # words for a blog post, seconds for a video; 0 for the rest
    title: str = ""
    body: str = "{}"  # JSON: {"summary", "rows"} for a post or video, {"text"} (Markdown) for the rest
    stage: str = Field(default="draft", sa_column_kwargs={"server_default": "draft"})  # draft, review, ready, published
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class HeadlineSet(SQLModel, table=True):
    """News-style headlines the AI wrote for one view of the dashboard: a scope and its filters, such as the board
    filtered to Reddit or one competitor's page. The newest set per view is shown; older ones are kept."""

    __tablename__ = "headline_set"

    id: Optional[int] = Field(default=None, primary_key=True)
    key: str = Field(index=True)  # the scope and its filters, e.g. "complaints?app=wahed&source=reddit"
    label: str = ""  # what the view is, in words
    items: str = "[]"  # JSON: [{"headline", "dek"}]
    created_at: datetime = Field(default_factory=utcnow)


class SearchConsolePull(SQLModel, table=True):
    """One read of Google Search Console: the searches the site showed up for over the last 90 days."""

    __tablename__ = "search_console_pull"

    id: Optional[int] = Field(default=None, primary_key=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: Optional[datetime] = None
    status: str = "running"  # running, completed, failed
    site: str = ""  # the property this read came from: its searches are shown only while it is still the one set
    start_date: str = ""  # the days Search Console reported on, YYYY-MM-DD
    end_date: str = ""
    rows: int = 0  # searches kept
    error: str = ""
    owner: int = 0  # the process reading it: a restart closes a running read only once that process is gone (db.py)


class SearchTerm(SQLModel, table=True):
    """A search people typed into Google that showed the site, totalled over the last pull's days. Each pull replaces them all."""

    __tablename__ = "search_term"

    id: Optional[int] = Field(default=None, primary_key=True)
    query: str = Field(index=True, unique=True)
    clicks: int = 0
    impressions: int = 0
    position: float = 0.0  # average position in Google's results, weighted by impressions; 1 is the top
    page: str = ""  # the site's page Google showed most often for it
    pull_id: Optional[int] = Field(default=None, foreign_key="search_console_pull.id", index=True)


class ApiUsage(SQLModel, table=True):
    """What one paid or metered API was used for on one day, summed over every call (usage.py).

    cost is the dollars known when the call was made: Claude and OpenRouter tokens at the model's price, an Apify run's
    own reported cost, 0 for free APIs. unpriced counts the units whose price wasn't known then (Firecrawl and Tavily
    credits, results of an Apify run that reported no cost, tokens of a model with no listed price); the Costs card
    prices them at the unit price set in Settings, so changing plan changes the estimate."""

    __tablename__ = "api_usage"
    __table_args__ = (UniqueConstraint("day", "api"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    day: str = Field(index=True)  # YYYY-MM-DD, UTC
    api: str = Field(index=True)
    calls: int = 0
    units: float = 0.0  # tokens, credits, results, quota units or requests, as usage.APIS says
    cost: float = 0.0
    unpriced: float = 0.0


class SearchTermSnapshot(SQLModel, table=True):
    """A search as one Search Console pull saw it. Kept for every pull, so the SEO hub can say what moved since the last."""

    __tablename__ = "search_term_snapshot"

    id: Optional[int] = Field(default=None, primary_key=True)
    pull_id: int = Field(foreign_key="search_console_pull.id", index=True)
    query: str
    clicks: int = 0
    impressions: int = 0
    position: float = 0.0
    page: str = ""


class SearchConsoleDay(SQLModel, table=True):
    """The whole site's clicks and impressions on one day, from the last pull. Each pull replaces them all."""

    __tablename__ = "search_console_day"

    day: str = Field(primary_key=True)  # YYYY-MM-DD
    clicks: int = 0
    impressions: int = 0
    position: float = 0.0


class SeoCluster(SQLModel, table=True):
    """A group of searches one pillar page and its posts aim at: one target keyword and its close variants."""

    __tablename__ = "seo_cluster"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    keyword: str  # the target keyword
    keywords: str = ""  # secondary keywords, one per line
    notes: str = ""
    priority: int = 2  # 1 high, 2 medium, 3 low
    created_at: datetime = Field(default_factory=utcnow)


class SeoKeyword(SQLModel, table=True):
    """A search the site wants to rank for. The SEO dashboard shows where the site ranks for it and what to write to climb."""

    __tablename__ = "seo_keyword"

    id: Optional[int] = Field(default=None, primary_key=True)
    keyword: str = Field(index=True, unique=True)  # lower case, single spaces
    created_at: datetime = Field(default_factory=utcnow)


class SeoQuestionPhrase(SQLModel, table=True):
    """A short search people would type for a forum question, named by the AI, so a keyword tool can count its searches:
    a whole question as asked on a forum is almost never searched word for word."""

    __tablename__ = "seo_question_phrase"
    __table_args__ = (UniqueConstraint("question_id", "phrase"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    question_id: int = Field(foreign_key="content_question.id", index=True)
    phrase: str = Field(index=True)  # lower case, single spaces
    created_at: datetime = Field(default_factory=utcnow)


class SeoVolume(SQLModel, table=True):
    """Google's average monthly searches for a phrase, from a keyword tool (Google Ads data through DataForSEO)."""

    __tablename__ = "seo_volume"

    id: Optional[int] = Field(default=None, primary_key=True)
    phrase: str = Field(index=True, unique=True)  # lower case, single spaces
    searches: Optional[int] = None  # average a month over the last 12; None when Google has no number for it
    location: str = ""  # where the searches were counted, e.g. United States
    fetched_at: datetime = Field(default_factory=utcnow)


class SeoTitleIdea(SQLModel, table=True):
    """A blog title the AI suggested for a keyword. Picking one makes a post in the content calendar."""

    __tablename__ = "seo_title_idea"

    id: Optional[int] = Field(default=None, primary_key=True)
    keyword: str = Field(index=True)  # lower case, single spaces, as SeoKeyword
    title: str
    angle: str = ""  # what the post covers and for whom
    kind: str = ""  # guide, how-to, question, comparison, checklist, list
    answers: str = "[]"  # JSON: the forum questions it answers
    post_id: Optional[int] = Field(default=None, foreign_key="seo_post.id")
    created_at: datetime = Field(default_factory=utcnow)


class SeoPost(SQLModel, table=True):
    """A page on the content calendar, from idea to published. Once it has a live URL, Search Console's numbers show
    how it ranks."""

    __tablename__ = "seo_post"

    id: Optional[int] = Field(default=None, primary_key=True)
    cluster_id: Optional[int] = Field(default=None, foreign_key="seo_cluster.id", index=True)
    title: str
    keyword: str = ""  # the post's target keyword
    slug: str = ""
    status: str = "idea"  # idea, planned, drafting, review, published
    due: str = ""  # YYYY-MM-DD
    url: str = ""  # the live page, once published
    meta_title: str = ""
    meta_description: str = ""
    body: str = ""  # Markdown
    notes: str = ""
    draft_id: Optional[int] = Field(default=None, foreign_key="draft.id")
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    published_at: Optional[datetime] = None


class LinkedInSearch(SQLModel, table=True):
    """Agent 8: one search of recent public LinkedIn posts, topic by topic (linkedin.TOPICS)."""

    __tablename__ = "linkedin_search"

    id: Optional[int] = Field(default=None, primary_key=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: Optional[datetime] = None
    topics: str  # comma-separated topic keys
    status: str = "running"  # running, completed, stopped, failed
    total: int = 0  # topics to search
    done: int = 0
    note: str = ""
    error: str = ""


class LinkedInLead(SQLModel, table=True):
    """Someone who posted or commented in public about one of the topics, kept across searches with their words as the
    reason to write. A lead, or a partner when their headline says they work in finance.
    Only what they published: their name, profile link, headline and the post. Never a guess at their religion or
    ethnicity, and nothing here is sent to an AI."""

    __tablename__ = "linkedin_lead"

    id: Optional[int] = Field(default=None, primary_key=True)
    key: str = Field(index=True, unique=True)  # the profile link, in lower case
    name: str = ""
    headline: str = ""
    profile_url: str
    topic: str = Field(index=True)  # linkedin.TOPICS key of the post kept
    kind: str = Field(default="lead", index=True)  # lead, or partner: someone in finance who posts about it for work
    post_url: str = ""
    post_text: str = ""
    posted_at: Optional[datetime] = None
    seen: int = 1
    status: str = "new"  # new, interested, contacted, talking, client, not_for_us
    search_id: Optional[int] = Field(default=None, foreign_key="linkedin_search.id", index=True)
    found_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)


class TriageItem(SQLModel, table=True):
    """This week's queue: when an agent's item was first shown, put off until, or decided. An item shown but left
    undecided for two weeks leaves the queue so the next one gets its turn; Later puts it off for four weeks."""

    __tablename__ = "triage_item"
    __table_args__ = (UniqueConstraint("agent", "key"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    agent: str = Field(index=True)  # hibernate.AgentId
    key: str  # the item's id, or a holding's ticker
    title: str = ""  # what it was called when decided, for the log
    shown_at: Optional[datetime] = None
    later_until: Optional[datetime] = None
    action: str = ""  # act, drop, exclude, watch or clear once decided
    decided_at: Optional[datetime] = Field(default=None, index=True)


class OdooLink(SQLModel, table=True):
    """A find sent to the team's Odoo CRM, and the lead it became there, so it is never sent twice."""

    __tablename__ = "odoo_link"
    __table_args__ = (UniqueConstraint("kind", "item_id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str  # linkedin, organization or conference
    item_id: int
    odoo_id: int
    sent_at: datetime = Field(default_factory=utcnow)


class OdooExport(SQLModel, table=True):
    """A find's identity in Odoo, fixed before its first send: the marker its lead carries. It never changes after,
    even when the find's key is cleaned up, so a send retried after a lost answer still finds that lead."""

    __tablename__ = "odoo_export"
    __table_args__ = (UniqueConstraint("kind", "item_id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str
    item_id: int
    fingerprint: str


class OdooAlias(SQLModel, table=True):
    """A marker a merged find left behind: its lead may be in Odoo from a send whose answer was lost, so the find it
    was merged into looks for that marker too, under its own number."""

    __tablename__ = "odoo_alias"

    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str
    item_id: int  # the find that owns it now
    marker: str
