import json
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Optional

import httpx
from sqlmodel import Session

from .. import usage
from ..providers import PROVIDERS, Provider
from ..settings import read
from . import Assignment, IssueRef, RawComplaint
from .appstore import fetch_app_store_complaints
from .claude import ClaudeChat
from .collector import collect_with_deep_agent
from .deep import chat_model
from .orchestrator import StopWhenAsked
from ..focus import Terms
from .apify_reddit import ApifyReddit
from .reddit import RedditClient, collect_market, collect_reddit
from .retry import DailyLimitReached, StopRequested, retry_rate_limited
from .search import DuckDuckGoSearch, FirecrawlSearch, YEAR, Lookback, SearchChain, SearchHit, SearchTool, TavilySearch, Window
from .sweep import source_of, sweep_app, sweep_market
from .youtube import YouTubeClient, collect_youtube, youtube_market
from ..no_ai import group_by_rules
from ..stores import StoreReader


ASSIGN_PROMPT = """You group user complaints about AI agent builders and automation platforms into issues.
Existing issues (id: title):
{issues}

New complaint summary: {summary}
New complaint text: {text}

If it describes the same underlying problem as an existing issue, reply with that issue's id.
Otherwise reply with issue_id null and a short new title (3 to 8 words) and a one-word theme (Pricing, Reliability, Learning, Integrations, Privacy, Support, UX, Other).
Reply with ONLY JSON: {{"issue_id": <id or null>, "title": "<title>", "theme": "<theme>"}}"""


class NotConfigured(Exception):
    pass


MEMORY_DIR = Path("data/agent-memory")  # the only folder the agents may write: their search notes
DEEP_SEARCHES = 6  # per app and run: the deep agent's searches, on top of the sweep's fixed ones
FALLBACK_NOTE = "The deep agent couldn't run for "
NO_AI_NOTE = (
    "Every AI provider's daily limit was used up, so the rest of this run kept collecting with the store scraping and web "
    "searches, and sorted complaints into broad issues with keyword rules instead of AI."
)


class CappedSearch:
    """The deep agent's search tool: records every url it returns, and returns nothing after a few searches."""

    def __init__(self, search: SearchTool, cap: int, skip: frozenset[str] = frozenset()) -> None:
        self.tool, self.cap, self.count = search, cap, 0
        self.urls: set[str] = set()
        self.skip = skip  # pages complaints were already saved from: the model never reads them again

    def search(
        self, query: str, include_domains: Optional[list[str]] = None, max_results: int = 8, when: Optional[Window] = None
    ) -> list[SearchHit]:
        if self.count >= self.cap:
            return []
        self.count += 1
        hits = [hit for hit in self.tool.search(query, include_domains, max_results, when=when) if hit.url not in self.skip]
        self.urls.update(hit.url for hit in hits)
        return hits


class RealAgent:
    """Collects the web with a deep agent (github.com/langchain-ai/deepagents) that plans its own searches, plus a fixed
    search sweep that needs no AI; the stores, YouTube comments and Reddit's API stay plain code. The model then groups
    what was found, 20 complaints to a call.

    `backups` are (provider name, model) pairs, tried in order once the current provider's daily cap is used up."""

    def __init__(
        self, model, search: SearchTool, http: Optional[httpx.Client], sleep: Callable[[float], None] = time.sleep,
        memory_dir: Path = MEMORY_DIR, backups: Optional[list[tuple[str, Any]]] = None, primary_name: str = "The model provider",
        reddit: Optional[RedditClient] = None, youtube: Optional[YouTubeClient] = None, apify_reddit: Optional[ApifyReddit] = None,
    ):
        self.model, self.search, self.http, self.sleep, self.memory_dir = model, search, http, sleep, memory_dir
        self.backups = list(backups or [])
        self.primary_name = primary_name
        self.notes: list[str] = []  # what the run should tell the user, such as a switch of provider
        self.should_stop: Callable[[], bool] = lambda: False  # set by the pipeline: the Stop button
        self.reddit, self.youtube, self.apify_reddit = reddit, youtube, apify_reddit
        self.terms: dict[str, Terms] = {}  # per app, set by the pipeline through focus_on()
        self.ai_out = ""  # set once every provider's daily limit is used up: keyword rules stand in for the model
        self.lookback: Lookback = YEAR  # days this step looks back (None: all time); set by freshen() before each step
        self.known: set[str] = set()  # pages complaints were already saved from; set by freshen()
        self.searches_market = True
        self.tidies = True  # at the end of a run, the model merges issues that describe the same problem (tidy.py)
        # The stores first: free, fast and full of complaints. Each step is one row in the run history.
        self.sources: tuple[str, ...] = (
            "app_store", "google_play", "web", *(("reddit",) if apify_reddit else ()), *(("youtube",) if youtube else ())
        )
        # Reads both stores with pinned IDs and keeps every review with its rating (see issue_radar/stores.py).
        self.stores: Optional[StoreReader] = StoreReader(http) if http is not None else None

    def switch_provider(self) -> bool:
        """Move to the next provider with a saved key. False when none is left, so the run stops as before."""
        if not self.backups:
            return False
        name, model = self.backups.pop(0)
        self.notes.append(f"{self.primary_name}'s daily limit was used up, so this run switched to {name}.")
        self.model, self.primary_name = model, name
        return True

    def spend_note(self) -> str:
        """What this run's Claude calls cost, when Claude was the model or a backup that took over."""
        models = [self.model, *(model for _name, model in self.backups)]
        return " ".join(note for model in models if isinstance(model, ClaudeChat) and (note := model.spend_note()))

    def out_of_ai(self, reason: str) -> None:
        if not self.ai_out:
            self.ai_out = reason
            self.notes.append(NO_AI_NOTE)

    def collect(self, app_name: str, source: str, kind: str = "agent_builder") -> list[RawComplaint]:
        if source == "app_store":
            if self.http is None:
                raise RuntimeError("No HTTP client for the App Store.")
            return fetch_app_store_complaints(self.http, app_name)
        terms = self.terms.get(app_name, Terms())
        if source == "youtube":
            return collect_youtube(self.youtube, app_name, self.should_stop, terms.aliases, terms.queries) if self.youtube else []
        if source == "reddit":
            if self.apify_reddit is not None:  # Reddit now approves API keys case by case, so Apify reads it instead
                return self.apify_reddit.collect(app_name, terms.aliases, self.lookback, terms.subreddits, terms.focus)
            return collect_reddit(self.reddit, app_name, terms.aliases) if self.reddit else []
        # "web" and anything older: the deep agent, then the sweep, which covers Reddit, Quora, review sites and the open
        # web with fixed searches. The sweep stays because it finds far more than a free model's few searches.
        try:
            found = [] if self.ai_out else self.deep_collect(app_name, kind)
        except StopRequested:
            raise
        except DailyLimitReached as error:  # no AI left today: the sweep needs none, so it still covers the web
            found = []
            self.out_of_ai(str(error))
        except Exception:  # the model can't call tools, or never gave a valid answer: the sweep still runs
            found = []
            self.note_fallback(app_name)
        texts = {complaint.text.lower() for complaint in found}
        swept = sweep_app(self.search, app_name, terms.aliases, should_stop=self.should_stop, extra=terms.queries)
        found += [c for c in swept if c.text.lower() not in texts]
        if self.reddit is not None:
            found += collect_reddit(self.reddit, app_name, terms.aliases)
        return found

    def deep_collect(self, app_name: str, kind: str) -> list[RawComplaint]:
        """The deep agent's complaints about one app. Only those whose url one of its searches returned are kept."""
        if self.model is None:  # deepagents would pick its own default model: never run on a model the user didn't choose
            raise RuntimeError("No model to run the deep agent.")
        capped = CappedSearch(self.search, DEEP_SEARCHES, skip=frozenset(self.known))
        while True:
            try:
                found = collect_with_deep_agent(
                    chat_model(self.model), capped, "web", app_name, sleep=self.sleep, kind=kind,
                    callbacks=[StopWhenAsked(self.should_stop)],
                )
                break
            except DailyLimitReached:
                if not self.switch_provider():
                    raise
        return [replace(c, source=c.source or source_of(c.url)) for c in found if c.url in capped.urls]

    def focus_on(self, app_name: str, terms: Terms) -> None:
        """The app's extra spellings, subreddits and searches (focus.py), used by every source for that app."""
        self.terms[app_name] = terms

    def freshen(self, lookback: Lookback, known: set[str]) -> None:
        """Before each step of a run: how many days back to look (None: all time), and the pages already read, which
        the deep agent skips. A first read reaches as far back as Settings says; later ones only back past the last."""
        self.lookback, self.known = lookback, known
        set_lookback = getattr(self.search, "set_lookback", None)
        if set_lookback is not None:
            set_lookback(lookback)

    def note_fallback(self, app_name: str) -> None:
        """One note for the run, naming every app the sweep had to cover alone."""
        earlier = next((note for note in self.notes if note.startswith(FALLBACK_NOTE)), None)
        apps = earlier[len(FALLBACK_NOTE) :].split(", so")[0].split(", ") if earlier else []
        if earlier:
            self.notes.remove(earlier)
        self.notes.append(f"{FALLBACK_NOTE}{', '.join([*apps, app_name])}, so the fixed sweep covered the web alone.")

    def collect_market(self, apps: list[str]) -> list[tuple[str, RawComplaint]]:
        """Searches with no app name; each find comes with the watchlist app it names."""
        found = sweep_market(self.search, apps, self.should_stop)
        if self.youtube is not None:
            found += youtube_market(self.youtube, apps, self.should_stop)
        if self.reddit is not None:
            found += collect_market(self.reddit, apps)
        return found

    def assign(self, complaint: RawComplaint, issues: list[IssueRef]) -> Assignment:
        fallback = Assignment(issue_id=None, title=complaint.summary or complaint.text[:60])
        for issue in issues:
            if issue.title.strip().lower() == complaint.summary.strip().lower():
                return Assignment(issue_id=issue.id, title=issue.title)
        if not issues:
            return fallback
        if self.ai_out:
            return group_by_rules([complaint], issues, keep_all=True)[0]
        listing = "\n".join(f"{issue.id}: {issue.title}" for issue in issues[:60])
        prompt = ASSIGN_PROMPT.format(issues=listing, summary=complaint.summary, text=complaint.text[:600])
        try:
            reply = self.ask(prompt)
        except DailyLimitReached as error:
            self.out_of_ai(str(error))
            return group_by_rules([complaint], issues, keep_all=True)[0]
        try:
            data = json.loads(reply[reply.find("{") : reply.rfind("}") + 1])
        except json.JSONDecodeError:
            return fallback
        issue_id = data.get("issue_id")
        title = str(data.get("title") or fallback.title).strip()
        if issue_id in {issue.id for issue in issues}:
            return Assignment(issue_id=issue_id, title=title)
        return Assignment(issue_id=None, title=title or fallback.title, theme=str(data.get("theme") or ""))

    def ask(self, prompt: str) -> str:
        """One model call. A provider or network failure is raised, so the run can stop this source and retry later
        instead of filling the board with one-off cards. A used-up daily cap moves on to the backup provider first."""
        if self.should_stop():
            raise StopRequested()
        while True:
            try:
                return str(retry_rate_limited(lambda: self.model.invoke(prompt).content, sleep=self.sleep))
            except DailyLimitReached:
                if not self.switch_provider():
                    raise

    def assign_many(self, complaints: list[RawComplaint], issues: list[IssueRef]) -> list[Assignment]:
        """Up to a batch of complaints in one call: which are real complaints, and which issue each belongs to.

        An item the model's reply leaves out (or a reply that can't be read) comes back with no title: it is saved
        ungrouped and grouped by the next run, instead of becoming a card titled with the review's headline ("Terrible")."""
        fallbacks = [Assignment(issue_id=None, title="") for _complaint in complaints]
        if not complaints:
            return []
        if self.ai_out:
            return group_by_rules(complaints, issues)
        listing = "\n".join(
            f"{issue.id} | {issue.title} | {issue.theme or '-'} | {issue.mentions}" for issue in issues[:LISTED_ISSUES]
        ) or "(none yet)"
        numbered = "\n".join(
            f"{n}. summary: {complaint.summary}\n   text: {complaint.text[:500]}" for n, complaint in enumerate(complaints, start=1)
        )
        try:
            reply = self.ask(BATCH_PROMPT.format(issues=listing, complaints=numbered))
        except DailyLimitReached as error:  # every provider is out for the day: the run goes on with keyword rules
            self.out_of_ai(str(error))
            return group_by_rules(complaints, issues)
        try:
            rows = json.loads(reply[reply.find("[") : reply.rfind("]") + 1])
        except json.JSONDecodeError:
            return fallbacks
        known = {issue.id for issue in issues}
        result = list(fallbacks)
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not isinstance(row.get("n"), int) or not 1 <= row["n"] <= len(complaints):
                continue
            index = row["n"] - 1
            if row.get("keep") is False:
                result[index] = Assignment(issue_id=None, title="", keep=False)
                continue
            title = str(row.get("title") or "").strip()
            if row.get("issue_id") in known:
                result[index] = Assignment(issue_id=row["issue_id"], title=title or "existing")
            elif title:
                result[index] = Assignment(issue_id=None, title=title, theme=str(row.get("theme") or ""))
        return result


LISTED_ISSUES = 150  # existing issues shown to the model, biggest first

BATCH_PROMPT = """You sort user complaints about AI agent builders and automation platforms into issues: recurring
product problems a product team could fix, and that Hyko.ai could turn into features.

Existing issues, biggest first (id | title | theme | mentions):
{issues}

New items, numbered:
{complaints}

For each item decide:
- keep: false if it is not a complaint about a problem with an AI agent builder or automation tool, else true. Not complaints: praise, a
  question with no problem, ads, off-topic text, and anything written by a publisher or the company rather than a user:
  app reviews and comparisons by websites, how-to guides, promotion terms, company descriptions, statistics tables,
  news that reports no user's problem. Also false when the text is about a different company with a similar name
  (for example the word "make" in a sentence is not Make.com, and Dust the band is not Dust the AI tool).
- issue_id: the id of an existing issue about the same underlying problem. Prefer an existing issue whenever it fits,
  even if the words differ: "my zap failed again with no error" belongs in "Workflows fail without an error". Use null only for a
  problem no existing issue covers.
- title: for a new issue, name the problem in 3 to 8 words: what goes wrong, and where (for example "Workflows fail
  without an error", "Credits run out mid-month"). Never a feeling or a verdict ("Terrible", "Worst app ever",
  "Misleading"), never an app name, never one person's details. If the item only says the app is bad and names no
  problem, use the title "General dissatisfaction, no detail".
- Items with the same new problem get the exact same title.
- theme: one word (Pricing, Reliability, Learning, Integrations, Privacy, Support, UX, Other).
Reply with ONLY a JSON list, one object per item:
[{{"n": 1, "keep": true, "issue_id": <id or null>, "title": "<title>", "theme": "<theme>"}}]"""


def gtmos_model() -> Any:
    """Inside GTM OS every model call goes to its internal AI endpoint (GTMOS_AI_URL), which serves the workspace's
    AI mode: its provider keys with their failover, or Claude Code. GTM OS keeps the keys and counts the spend."""
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model="gtm-os", api_key=os.environ.get("GTMOS_AI_TOKEN", ""), base_url=os.environ["GTMOS_AI_URL"],
        temperature=0.2, timeout=600, max_retries=0,
    )


def build_real_agent(session: Session) -> RealAgent:
    current = read(session)
    provider = PROVIDERS[current.provider]
    key = getattr(current, provider.key_setting).get_secret_value()
    if not key and not os.environ.get("GTMOS_AI_URL"):
        raise NotConfigured(f"Add your {provider.name} API key in Settings, then run again.")
    from langchain_openai import ChatOpenAI

    def chat(option: Provider, option_key: str) -> Any:
        model_id = getattr(current, option.model_setting)
        if option.id == "anthropic":
            return ClaudeChat(option_key, model_id)
        return ChatOpenAI(
            model=model_id, api_key=option_key, base_url=option.base_url, temperature=0.2, timeout=180, max_retries=0,
            callbacks=[usage.usage_callback(option.id, model_id)],
        )

    if os.environ.get("GTMOS_AI_URL"):  # GTM OS does the failover between its own providers
        model, backups, primary_name = gtmos_model(), [], "GTM OS"
    else:
        model, primary_name = chat(provider, key), provider.name
        # Every other provider with a saved key is a backup for when this one's daily cap runs out.
        backups = [
            (other.name, chat(other, other_key))
            for other in PROVIDERS.values()
            if other.id != provider.id and (other_key := getattr(current, other.key_setting).get_secret_value())
        ]
    reddit_id, reddit_secret = current.reddit_client_id.get_secret_value(), current.reddit_client_secret.get_secret_value()
    reddit = RedditClient(reddit_id, reddit_secret) if reddit_id and reddit_secret else None
    youtube_key = current.youtube_api_key.get_secret_value()
    apify_token = current.apify_api_token.get_secret_value()
    # Every search tool with a key, those with limits first: Firecrawl reads whole pages (credits per page), Tavily
    # returns page text (a credit per search), DuckDuckGo needs no key and has no cap, so it is the last fallback.
    firecrawl_key, tavily_key = current.firecrawl_api_key.get_secret_value(), current.tavily_api_key.get_secret_value()
    tools: list[SearchTool] = [
        *([FirecrawlSearch(firecrawl_key)] if firecrawl_key else []),
        *([TavilySearch(tavily_key)] if tavily_key else []),
        DuckDuckGoSearch(),
    ]
    search = SearchChain(tools)
    agent = RealAgent(
        model=model, search=search, http=httpx.Client(headers={"User-Agent": "IssueRadar/0.1"}),
        backups=backups, primary_name=primary_name, reddit=reddit, youtube=YouTubeClient(youtube_key) if youtube_key else None,
        apify_reddit=ApifyReddit(apify_token) if apify_token else None,
    )
    search.notes = agent.notes  # a tool dropped mid-run is said in the run's note, like a switch of model provider
    return agent
