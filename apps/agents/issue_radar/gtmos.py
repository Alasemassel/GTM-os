"""Telling GTM OS that an agent's run ended, so it copies that agent's finds into its workbooks right away instead of
at its next five-minute pass. Best effort: GTM OS down or slow never touches the run, and outside GTM OS
(no GTMOS_AI_URL) this does nothing."""

import logging
import os
import threading
from typing import Any

import httpx

log = logging.getLogger(__name__)

# The agent each search table belongs to; outreach searches say theirs (msa, mosque, network) in their kind.
AGENT_OF_TABLE = {"screen_run": "screen", "conference_search": "conferences", "content_search": "content",
                  "linkedin_search": "linkedin", "run": "radar"}


def agent_of(search: Any) -> str:
    table = getattr(type(search), "__tablename__", "")
    return getattr(search, "kind", "") if table == "outreach_search" else AGENT_OF_TABLE.get(table, "")


def post(agent: str) -> None:
    base = os.environ.get("GTMOS_AI_URL", "")
    try:
        httpx.post(base.rstrip("/") + "/finished", json={"agent": agent}, timeout=10,
                   headers={"Authorization": "Bearer " + os.environ.get("GTMOS_AI_TOKEN", "")}).raise_for_status()
    except httpx.HTTPError:
        log.warning("Couldn't tell GTM OS that %s finished; its five-minute pass will copy the finds", agent)


def finished(agent: str) -> None:
    """Tells GTM OS in the background; returns at once."""
    if agent and os.environ.get("GTMOS_AI_URL"):
        threading.Thread(target=post, args=(agent,), daemon=True).start()
