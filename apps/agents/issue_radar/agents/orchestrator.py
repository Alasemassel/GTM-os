"""One orchestrator per app: it delegates to a sub-agent per source, merges their answers and keeps search notes.

How the pieces fit:
- Each source (reddit, review_sites, web) is a compiled sub-agent. It runs the same deep agent as before, with its
  domain-filtered search tool, the JSON check and its one repair. What it found is recorded here, in code, so the
  orchestrator can only decide what to keep: it can't change a complaint's words or invent a URL.
- The orchestrator delegates, removes duplicates across sources, and writes short search tips to its notes.
  Its final answer is checked like a sub-agent's, with one repair; if that fails too, every sub-agent result is kept.
- A source the orchestrator never delegated to still runs, directly. A sub-agent that fails fails only its source.
- Notes live in one folder on disk (`/memory/` for the agent). Every other path is in-memory scratch,
  and the permissions refuse writes outside `/memory/` anyway.
"""

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from deepagents import CompiledSubAgent, create_deep_agent
from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend
from deepagents.middleware.filesystem import FilesystemPermission
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from . import RawComplaint
from .collector import KIND_FOCUS, REPAIR, collect_with_deep_agent, last_text, parse_complaints
from .retry import DailyLimitReached, StopRequested, retry_rate_limited
from .search import SearchTool

AGENT_SOURCES = ("reddit", "review_sites", "web")  # the App Store stays plain code, outside the agents
NOTES_FILE = "search-notes.md"
NOTES_PATH = f"/memory/{NOTES_FILE}"
NOTES_START = "# Search notes\n\nShort tips per source: query wording that found real complaints, sites that returned only ads or nothing.\n"
ORCHESTRATOR_MARK = "You coordinate complaint research"

SUBAGENT_DESCRIPTIONS = {
    "reddit": "Finds complaints in Reddit posts and comments.",
    "review_sites": "Finds complaints on review sites such as Trustpilot, Sitejabber and ConsumerAffairs.",
    "web": "Finds complaints on forums, blogs, social posts and news across the open web.",
}

ORCHESTRATOR_PROMPT = """You coordinate complaint research about one app among {focus}.
You have one helper per source: {helpers}. Use the task tool to send each of them one task, one at a
time. In each task, name the app and add any tips from your search notes for that source.

When all of them have answered:
1. Merge their complaint lists. Drop duplicates (the same complaint found twice; keep one) and anything that is not a
   real product complaint. Never add a complaint a helper did not return, and never change a URL.
2. Update {notes} with edit_file or write_file: a few short tips for next time per source, such as query wording that
   found real complaints, or sites that gave only ads or nothing. Tips only: never complaint text, names or handles.
   Write nowhere else.

Finish with ONLY a JSON object, no other text:
{{"complaints": [{{"url": "...", "author": "...", "posted_at": "...", "text": "...", "summary": "...", "severity": 2,
"mentions": [], "source": "{source_names}"}}]}}
If nothing was found, return {{"complaints": []}}."""


@dataclass
class AppCollection:
    """What one orchestrated run found for an app, per source, and which sources failed and why."""

    found: dict[str, list[RawComplaint]] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    limit: str = ""  # set when the provider's daily cap was hit; the pipeline stops the run


class RequestCounter(BaseCallbackHandler):
    """Counts model requests, to compare the orchestrator's cost with one agent per source."""

    def __init__(self) -> None:
        self.requests = 0

    def on_chat_model_start(self, serialized, messages, **kwargs) -> None:
        self.requests += 1

    def on_llm_start(self, serialized, prompts, **kwargs) -> None:
        self.requests += 1


class StopWhenAsked(BaseCallbackHandler):
    """Raises StopRequested before any model or tool call once the user has pressed Stop."""

    raise_error = True

    def __init__(self, should_stop: Callable[[], bool]) -> None:
        self.should_stop = should_stop

    def check(self) -> None:
        if self.should_stop():
            raise StopRequested()

    def on_chat_model_start(self, serialized, messages, **kwargs) -> None:
        self.check()

    def on_llm_start(self, serialized, prompts, **kwargs) -> None:
        self.check()

    def on_tool_start(self, serialized, input_str, **kwargs) -> None:
        self.check()


def prepare_notes(memory_dir: Path) -> None:
    memory_dir.mkdir(parents=True, exist_ok=True)
    notes = memory_dir / NOTES_FILE
    if not notes.exists():
        notes.write_text(NOTES_START, encoding="utf-8")


def as_json(items: list[RawComplaint], source: str) -> str:
    return json.dumps({
        "complaints": [
            {"url": item.url, "author": item.author, "posted_at": item.posted_at.isoformat(), "text": item.text,
             "summary": item.summary, "severity": item.severity, "mentions": item.mentions, "source": source}
            for item in items
        ]
    })


def kept_urls(reply: str) -> set[str]:
    """The URLs in the orchestrator's final answer. Raises ValueError when it isn't the JSON asked for."""
    return {item.url for item in parse_complaints(reply)}


def orchestrate(
    model,
    search: SearchTool,
    app_name: str,
    memory_dir: Path,
    kind: str = "agent_builder",
    sleep: Callable[[float], None] = time.sleep,
    callbacks: Optional[list[BaseCallbackHandler]] = None,
    should_stop: Callable[[], bool] = lambda: False,
    sources: tuple[str, ...] = AGENT_SOURCES,
) -> AppCollection:
    """`sources` are the ones the agents search; a source read some other way (Reddit through its API) is left out."""
    result = AppCollection()
    prepare_notes(memory_dir)
    handlers: list[BaseCallbackHandler] = [*(callbacks or []), StopWhenAsked(should_stop)]
    if should_stop():
        raise StopRequested()

    def run_source(source: str, brief: str = "") -> None:
        if result.limit:
            result.failed[source] = result.limit  # the daily cap is used up: asking again only fails again
            return
        try:
            result.found[source] = collect_with_deep_agent(
                model, search, source, app_name, sleep=sleep, kind=kind, brief=brief, callbacks=handlers
            )
        except StopRequested:
            raise
        except Exception as error:  # one source failing must never stop the others
            result.failed[source] = str(error)
            if isinstance(error, DailyLimitReached):
                result.limit = str(error)

    def subagent(source: str) -> CompiledSubAgent:
        def call(state: dict) -> dict:
            brief = str(state["messages"][-1].content) if state.get("messages") else ""
            run_source(source, brief)
            if source in result.failed:
                return {"messages": [AIMessage(content=f"This source failed: {result.failed[source]}")]}
            return {"messages": [AIMessage(content=as_json(result.found[source], source))]}

        return CompiledSubAgent(name=source, description=SUBAGENT_DESCRIPTIONS[source], runnable=RunnableLambda(call))

    focus, _topics = KIND_FOCUS.get(kind, KIND_FOCUS["agent_builder"])
    orchestrator = create_deep_agent(
        model=model,
        tools=[],
        system_prompt=ORCHESTRATOR_PROMPT.format(
            focus=focus, notes=NOTES_PATH, helpers=", ".join(sources), source_names=" | ".join(sources)
        ),
        subagents=[subagent(source) for source in sources],
        memory=[NOTES_PATH],
        backend=CompositeBackend(default=StateBackend(), routes={"/memory/": FilesystemBackend(root_dir=memory_dir, virtual_mode=True)}),
        permissions=[
            FilesystemPermission(operations=["write"], paths=["/memory/**"], mode="allow"),
            FilesystemPermission(operations=["write"], paths=["/**"], mode="deny"),
        ],
    )
    config = {"callbacks": handlers, "recursion_limit": 60}
    messages = [{"role": "user", "content": f"Find recent complaints about the app: {app_name}"}]

    keep: Optional[set[str]] = None
    try:
        state = retry_rate_limited(lambda: orchestrator.invoke({"messages": messages}, config=config), sleep=sleep)
        try:
            keep = kept_urls(last_text(state))
        except ValueError:
            followup = [*state["messages"], {"role": "user", "content": REPAIR}]
            state = retry_rate_limited(lambda: orchestrator.invoke({"messages": followup}, config=config), sleep=sleep)
            try:
                keep = kept_urls(last_text(state))
            except ValueError:
                keep = None  # two unreadable answers: keep every sub-agent result rather than lose the run's work
    except StopRequested:
        raise
    except Exception as error:
        if isinstance(error, DailyLimitReached):
            result.limit = str(error)
        # The orchestrator itself failed (rate limits, provider down). Sources it already finished keep their results.
        for source in sources:
            if source not in result.found:
                result.failed.setdefault(source, str(error))
        return result

    if keep is not None:
        # Delegated sources are trimmed to what the orchestrator kept; it can drop, never add.
        result.found = {source: [item for item in items if item.url in keep] for source, items in result.found.items()}

    for source in sources:
        if source not in result.found and source not in result.failed:
            run_source(source)  # the orchestrator never delegated it, so nothing it said applies
    return result
