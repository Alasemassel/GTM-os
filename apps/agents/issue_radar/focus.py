"""The competitors Hyko watches most closely, and the extra words each search uses for them.

Every tracked app is searched by its name. A focus app also gets:
- more spellings, so "Make.com" or "Zapier Agents" count as the app;
- the subreddits where its users actually talk, each searched for the app's name;
- extra web and YouTube searches about the things people complain about for that app;
- a deeper Reddit read (more posts per search).

Starred apps get the deeper read too, so starring a new competitor in Settings is enough to give it more attention;
its words come from the aliases saved on it.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from .models import TrackedApp

# When the focus words below were added. A focus app last read before this reads its whole first-run period again,
# once, so the new spellings, subreddits and searches reach back as far as the first run did. Pages already saved are
# skipped as always. Change this date whenever the words change enough to be worth another full read.
WORDS_ADDED = datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Terms:
    aliases: tuple[str, ...] = ()
    subreddits: tuple[str, ...] = ()
    queries: tuple[str, ...] = ()  # extra searches, used as they are by the web sweep and YouTube
    focus: bool = False


FOCUS: dict[str, Terms] = {
    "n8n": Terms(
        aliases=("n8n.io", "n8n cloud"),
        subreddits=("n8n", "automation", "selfhosted", "AI_Agents", "nocode"),
        queries=(
            "n8n review", "n8n problems", "n8n self-hosted issues", "n8n AI agent limitations", "n8n pricing executions",
            "leaving n8n", "n8n learning curve", "n8n trustpilot",
        ),
    ),
    "zapier": Terms(
        aliases=("Zapier Agents", "Zapier Central", "zapier.com"),
        subreddits=("zapier", "automation", "nocode", "smallbusiness", "AI_Agents"),
        queries=(
            "Zapier Agents review", "Zapier too expensive tasks", "Zapier zap failing", "leaving Zapier",
            "Zapier AI agent limitations", "Zapier customer support", "Zapier trustpilot",
        ),
    ),
    "make": Terms(
        aliases=("Make.com", "Integromat", "Make AI Agents"),
        subreddits=("Integromat", "automation", "nocode", "AI_Agents"),
        queries=(
            "Make.com review", "Make.com operations pricing problem", "Make.com scenario errors", "leaving Make.com",
            "Make.com AI agents review", "Make.com trustpilot",
        ),
    ),
    "lindy": Terms(
        aliases=("Lindy AI", "lindy.ai"),
        subreddits=("AI_Agents", "automation", "nocode", "ProductivityApps"),
        queries=(
            "Lindy AI review", "Lindy AI credits expensive", "Lindy AI agent problems", "Lindy AI alternatives",
            "Lindy AI trustpilot",
        ),
    ),
    "relevance ai": Terms(
        aliases=("Relevance AI", "relevanceai.com"),
        subreddits=("AI_Agents", "automation", "nocode"),
        queries=(
            "Relevance AI review", "Relevance AI pricing problem", "Relevance AI agent issues", "Relevance AI alternatives",
        ),
    ),
    "gumloop": Terms(
        aliases=("Gumloop AI", "gumloop.com"),
        subreddits=("AI_Agents", "automation", "nocode"),
        queries=("Gumloop review", "Gumloop credits pricing", "Gumloop problems", "Gumloop alternatives"),
    ),
}

# The competitors Issues Radar starts with (gtm/ICP.md); the team edits them on GTM OS's Agents tab afterwards.
DEFAULT_COMPETITORS: tuple[tuple[str, str], ...] = (
    *((name, "agent_builder") for name in (
        "Lindy", "Relevance AI", "Gumloop", "MindStudio", "Dust", "Sim AI", "Vellum", "Stack AI", "Botpress",
        "Microsoft Copilot Studio", "OpenAI Agent Builder", "Mistral Le Chat agents",
    )),
    *((name, "automation") for name in ("n8n", "Zapier", "Make", "Activepieces")),
)


def unique(words: list[str]) -> tuple[str, ...]:
    seen: dict[str, str] = {}
    for word in words:
        if word.strip() and word.strip().lower() not in seen:
            seen[word.strip().lower()] = word.strip()
    return tuple(seen.values())


def terms_for(app: TrackedApp) -> Terms:
    """The app's search words: its saved aliases, plus the focus list's when it is a focus app."""
    try:
        saved = [str(alias) for alias in json.loads(app.aliases or "[]")]
    except ValueError:
        saved = []
    known = FOCUS.get(app.name_key, Terms())
    names = {app.name.lower()}
    return Terms(
        aliases=tuple(alias for alias in unique([*saved, *known.aliases]) if alias.lower() not in names),
        subreddits=known.subreddits,
        queries=known.queries,
        focus=bool(app.starred) or app.name_key in FOCUS,
    )


def reread(name_key: str, last: Optional[datetime]) -> Optional[datetime]:
    """The last read to count from: none for a focus app last read before its words were added, so it reads it all."""
    if last is None or name_key not in FOCUS:
        return last
    moment = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
    return None if moment < WORDS_ADDED else last


def seed_competitors(session) -> int:
    """Adds the default competitors when none are tracked yet, starring the focus ones. Returns how many it added."""
    from sqlmodel import select

    if session.exec(select(TrackedApp)).first() is not None:
        return 0
    for name, kind in DEFAULT_COMPETITORS:
        session.add(TrackedApp(name=name, name_key=name.lower(), kind=kind, starred=name.lower() in FOCUS))
    session.commit()
    return len(DEFAULT_COMPETITORS)
