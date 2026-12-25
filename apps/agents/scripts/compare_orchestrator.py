"""Opt-in live comparison for ticket 13: the orchestrator against one agent per source, on one app.

Spends free-tier model requests (both versions run). It reads the saved provider, model and keys from the app's
database and writes nothing there. The orchestrator's search notes go to data/agent-memory as in a normal run.

Run from the api folder:  .venv/Scripts/python scripts/compare_orchestrator.py Betterment
The numbers are appended to docs/factory/test-report.md.
"""

import sys
import time
from datetime import datetime
from pathlib import Path

from langchain_openai import ChatOpenAI
from sqlmodel import Session

from issue_radar.agents.collector import collect_with_deep_agent
from issue_radar.agents.orchestrator import AGENT_SOURCES, RequestCounter, orchestrate
from issue_radar.agents.search import DuckDuckGoSearch, FallbackSearch, FirecrawlSearch, SearchTool, TavilySearch
from issue_radar.db import make_engine
from issue_radar.providers import PROVIDERS
from issue_radar.settings import read

REPORT = Path(__file__).resolve().parents[2] / "docs" / "factory" / "test-report.md"


def main(app_name: str) -> None:
    with Session(make_engine("sqlite:///data/issue-radar.db")) as session:
        current = read(session)
    provider = PROVIDERS[current.provider]
    key = getattr(current, provider.key_setting).get_secret_value()
    if not key:
        sys.exit(f"No {provider.name} key saved. Add it in Settings first.")
    model_id = getattr(current, provider.model_setting)

    def model(counter: RequestCounter):
        return ChatOpenAI(model=model_id, api_key=key, base_url=provider.base_url, temperature=0.2, timeout=180, max_retries=0, callbacks=[counter])

    tavily, firecrawl = current.tavily_api_key.get_secret_value(), current.firecrawl_api_key.get_secret_value()
    search: SearchTool = FallbackSearch(TavilySearch(tavily) if tavily else None, DuckDuckGoSearch())
    if firecrawl:
        search = FallbackSearch(FirecrawlSearch(firecrawl), search)

    rows: list[str] = []

    before = RequestCounter()
    started = time.monotonic()
    per_source: dict[str, str] = {}
    for source in AGENT_SOURCES:
        try:
            per_source[source] = str(len(collect_with_deep_agent(model(before), search, source, app_name)))
        except Exception as error:
            per_source[source] = f"failed ({str(error)[:60]})"
    rows.append(f"| One agent per source (ticket 08) | {' | '.join(per_source[s] for s in AGENT_SOURCES)} | {before.requests} | {time.monotonic() - started:.0f}s |")

    after = RequestCounter()
    started = time.monotonic()
    result = orchestrate(model(after), search, app_name, memory_dir=Path("data/agent-memory"))
    cells = [str(len(result.found[s])) if s in result.found else f"failed ({result.failed.get(s, '')[:60]})" for s in AGENT_SOURCES]
    rows.append(f"| Orchestrator (ticket 13) | {' | '.join(cells)} | {after.requests} | {time.monotonic() - started:.0f}s |")

    table = "\n".join([
        f"\n## Ticket 13 live comparison, {app_name}, {datetime.now():%Y-%m-%d %H:%M}",
        f"Model: {provider.name} {model_id}. Complaints found per source, and model requests (each tool step is one request).\n",
        f"| Version | {' | '.join(AGENT_SOURCES)} | Requests | Time |",
        "|---|---|---|---|---|---|",
        *rows,
        "",
    ])
    print(table)
    if not REPORT.exists():
        REPORT.write_text("# Issue Radar: test report\n", encoding="utf-8")
    with REPORT.open("a", encoding="utf-8") as report:
        report.write(table)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "Betterment")
