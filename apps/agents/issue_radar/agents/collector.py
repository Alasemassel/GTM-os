import json
import re
import time
from datetime import datetime, timezone
from typing import Callable, Optional

from deepagents import create_deep_agent
from pydantic import BaseModel, Field, ValidationError

from . import RawComplaint
from .retry import retry_rate_limited
from .search import SearchTool

DOMAINS: dict[str, Optional[list[str]]] = {
    "reddit": ["reddit.com"],
    "review_sites": ["trustpilot.com", "sitejabber.com", "consumeraffairs.com"],
    "web": None,
}

SOURCE_HINT = {
    "reddit": "Reddit posts and comments",
    "review_sites": "review sites such as Trustpilot",
    "web": "forums, blogs, social posts and news anywhere on the open web",
}

KIND_FOCUS = {
    "agent_builder": (
        "AI agent builders (tools to build AI agents and assistants without code)",
        "pricing, credits, agent errors, hallucinations, integrations, learning curve, browser automation, support, data privacy, self-hosting",
    ),
    "automation": (
        "workflow automation platforms (tools that connect apps and run automated workflows)",
        "pricing, task or execution limits, failed runs, broken integrations, learning curve, AI steps, support, self-hosting",
    ),
}

SYSTEM_PROMPT = """You research real user problems with {focus}.
Use the search_web tool to find recent public complaints about one app from {hint}.
Plan a few searches (for example the app name with: {topics}),
read the results, and keep only genuine complaints about a product problem. Skip ads, press releases, praise and general market talk.
Never invent a complaint or a URL: every item must come from a search result.

Finish with ONLY a JSON object, no other text:
{{"complaints": [{{"url": "<result url>", "author": "<handle or empty>", "posted_at": "<ISO date from the result if it shows one, otherwise empty>",
"text": "<the complaint in the user's words, under 500 characters>", "summary": "<the problem in 3 to 8 words>", "severity": <1 minor, 2 real, 3 severe>,
"mentions": ["<other AI or automation tools the person names, such as one they switched to; empty if none>"]}}]}}
If you find nothing, return {{"complaints": []}}."""

def system_prompt(source: str, kind: str = "agent_builder") -> str:
    focus, topics = KIND_FOCUS.get(kind, KIND_FOCUS["agent_builder"])
    return SYSTEM_PROMPT.format(focus=focus, topics=topics, hint=SOURCE_HINT[source])


REPAIR ='Your last reply was not valid. Reply with ONLY the JSON object {"complaints": [...]} and nothing else.'


class Extracted(BaseModel):
    url: str = ""
    author: str = ""
    posted_at: str = ""
    text: str = ""
    summary: str = ""
    severity: int = Field(default=2, ge=1, le=3)
    mentions: list[str] = []


class Extraction(BaseModel):
    complaints: list[Extracted] = []


def to_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def parse_complaints(reply: str) -> list[RawComplaint]:
    candidates = [reply]
    start, end = reply.find("{"), reply.rfind("}")
    if start != -1 and end > start:
        candidates.append(reply[start : end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
            if isinstance(data, list):
                data = {"complaints": data}
            extraction = Extraction.model_validate(data)
        except (json.JSONDecodeError, ValidationError):
            continue
        return [
            RawComplaint(
                url=item.url, author=item.author, posted_at=to_datetime(item.posted_at), text=item.text.strip(),
                summary=item.summary.strip() or item.text.strip()[:60], severity=item.severity,
                mentions=[name.strip() for name in item.mentions if name.strip()],
            )
            for item in extraction.complaints
            if re.match(r"https?://", item.url) and item.text.strip()
        ]
    raise ValueError("The model did not return a JSON list of complaints.")


# Enough of a full page (from Firecrawl) to hold several reviews, short enough for free models' context.
EXCERPT_CHARS = 1000


def make_search_tool(search: SearchTool, domains: Optional[list[str]]):
    def search_web(query: str) -> str:
        """Search the web for public pages. Returns the title, url and a text excerpt of each result."""
        hits = search.search(query, include_domains=domains, max_results=8)
        if not hits:
            return "No results."
        def show(hit) -> str:
            published = f"Published: {hit.published}\n" if hit.published else ""
            return f"{hit.title}\n{hit.url}\n{published}{hit.text[:EXCERPT_CHARS]}"

        return "\n\n".join(show(hit) for hit in hits)

    return search_web


def last_text(result: dict) -> str:
    content = result["messages"][-1].content
    if isinstance(content, list):
        return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return str(content)


def collect_with_deep_agent(
    model, search: SearchTool, source: str, app_name: str, sleep: Callable[[float], None] = time.sleep, kind: str = "agent_builder",
    brief: str = "",
    callbacks: Optional[list] = None,
) -> list[RawComplaint]:
    """`brief` is the orchestrator's task for this source, with its search tips; the app name always comes from code."""
    agent = create_deep_agent(
        model=model,
        tools=[make_search_tool(search, DOMAINS[source])],
        system_prompt=system_prompt(source, kind),
    )
    ask = f"Find recent complaints about the app: {app_name}"
    if brief and brief.strip() != ask:
        ask += "\n\nNotes from the coordinator:\n" + brief.strip()[:1500]
    messages = [{"role": "user", "content": ask}]
    config = {"callbacks": callbacks or []}
    result = retry_rate_limited(lambda: agent.invoke({"messages": messages}, config=config), sleep=sleep)
    try:
        return parse_complaints(last_text(result))
    except ValueError:
        followup = [*result["messages"], {"role": "user", "content": REPAIR}]
        result = retry_rate_limited(lambda: agent.invoke({"messages": followup}, config=config), sleep=sleep)
        return parse_complaints(last_text(result))
