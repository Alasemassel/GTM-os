"""A deep agent (github.com/langchain-ai/deepagents) for one research task of Agents 2 and 3: one company to screen,
or one country to search for events.

The agent plans its own searches with the search_web tool and, when allowed, opens pages with read_page. Code keeps
it honest and cheap:
- Every result its tools return is recorded here. Its answer may only cite those URLs; the pipeline drops the rest.
- Searches and page reads are capped per task, so one company or country costs a bounded number of calls.
- A used-up daily limit moves on to the next provider with a saved key, as everywhere else in the app.
- The Stop button is checked before every tool call.
"""

import html
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import httpx
from deepagents import create_deep_agent

from .collector import last_text
from .retry import DailyLimitReached, StopRequested, retry_rate_limited
from .search import SearchHit, SearchTool, Window

RESULTS_PER_SEARCH = 8
EXCERPT_CHARS = 700
PAGE_CHARS = 4000
RECURSION_LIMIT = 40  # model and tool steps per task: plenty for a few searches, a stop for a looping model
REPAIR = "Your last reply was not valid. Reply with ONLY the JSON array described in your instructions and nothing else."


@dataclass
class Research:
    reply: str
    hits: list[SearchHit] = field(default_factory=list)  # every result the tools returned, in order
    searches: int = 0
    reads: int = 0


def page_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer)\b.*?</\1>", " ", markup)
    return " ".join(html.unescape(re.sub(r"(?s)<[^>]+>", " ", markup)).split())


def make_tools(
    research: Research, search: SearchTool, http: Optional[httpx.Client], should_stop: Callable[[], bool],
    when: Optional[Window], max_searches: int, max_reads: int, skip: tuple[str, ...],
) -> list[Callable[[str], str]]:
    seen: dict[str, SearchHit] = {}

    def search_web(query: str) -> str:
        """Search the web. Returns the number, title, url, published date and an excerpt of each result."""
        if should_stop():
            raise StopRequested()
        if research.searches >= max_searches:
            return f"You have used all {max_searches} searches for this task. Give your answer now."
        research.searches += 1
        found = [hit for hit in search.search(query, None, RESULTS_PER_SEARCH, when=when) if not any(s in hit.url for s in skip)]
        if not found:
            return "No results."
        shown = []
        for hit in found:
            if hit.url not in seen:
                seen[hit.url] = hit
                research.hits.append(hit)
            text = " ".join((hit.text if len(hit.text.strip()) >= 200 or not hit.raw else hit.raw).split())[:EXCERPT_CHARS]
            shown.append(f"{hit.title}\n{hit.url}\nPublished: {hit.published[:10] or 'unknown'}\n{text}")
        return "\n\n".join(shown)

    def read_page(url: str) -> str:
        """Open a page that one of your searches returned and read its text, for example to find an event's dates."""
        if should_stop():
            raise StopRequested()
        if url not in seen or http is None:
            return "You can only open a url that one of your searches returned."
        if research.reads >= max_reads:
            return f"You have opened all {max_reads} pages for this task. Give your answer now."
        research.reads += 1
        try:
            response = http.get(url, timeout=30)
            response.raise_for_status()
        except httpx.HTTPError:
            return "That page could not be opened."
        return page_to_text(response.text)[:PAGE_CHARS] or "The page has no readable text."

    return [search_web, *([read_page] if max_reads else [])]


def chat_model(model: Any) -> Any:
    """The LangChain chat model a deep agent needs. Claude goes through the app's own SDK client elsewhere."""
    to_langchain = getattr(model, "chat_model", None)
    return to_langchain() if callable(to_langchain) else model


def investigate(
    agent: Any, system_prompt: str, task: str, *, http: Optional[httpx.Client] = None,
    should_stop: Callable[[], bool] = lambda: False, when: Optional[Window] = None,
    max_searches: int = 4, max_reads: int = 0, skip: tuple[str, ...] = (), sleep: Callable[[float], None] = time.sleep,
) -> Research:
    """Runs one deep agent task on the RealAgent's current model, moving to a backup provider if its daily cap is hit."""
    if agent.model is None:  # deepagents would pick its own default model: never run on a model the user didn't choose
        raise RuntimeError("No model to run the deep agent.")
    research = Research(reply="")
    tools = make_tools(research, agent.search, http, should_stop, when, max_searches, max_reads, skip)
    config = {"recursion_limit": RECURSION_LIMIT}
    while True:
        deep = create_deep_agent(model=chat_model(agent.model), tools=tools, system_prompt=system_prompt)
        try:
            result = retry_rate_limited(lambda: deep.invoke({"messages": [{"role": "user", "content": task}]}, config=config), sleep=sleep)
            reply = last_text(result)
            if "[" not in reply:
                followup = [*result["messages"], {"role": "user", "content": REPAIR}]
                reply = last_text(retry_rate_limited(lambda: deep.invoke({"messages": followup}, config=config), sleep=sleep))
            research.reply = reply
            return research
        except DailyLimitReached:
            if not agent.switch_provider():
                raise
