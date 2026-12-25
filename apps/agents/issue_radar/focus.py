"""The apps Wasat watches most closely, and the extra words each search uses for them.

Every tracked app is searched by its name. A focus app also gets:
- more spellings, so "Wahed Invest" or "Sarwa Trade" count as the app;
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
WORDS_ADDED = datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Terms:
    aliases: tuple[str, ...] = ()
    subreddits: tuple[str, ...] = ()
    queries: tuple[str, ...] = ()  # extra searches, used as they are by the web sweep and YouTube
    focus: bool = False


FOCUS: dict[str, Terms] = {
    "wahed": Terms(
        aliases=("Wahed Invest", "Wahed Investment", "wahed.com"),
        subreddits=("IslamicFinance", "MuslimLounge", "islam", "UKPersonalFinance", "HalalInvesting"),
        queries=(
            "Wahed Invest review", "Wahed halal investing experience", "Wahed withdrawal problem", "Wahed fees worth it",
            "Wahed app login problem", "Wahed gold sukuk review", "Wahed vs Musaffa", "Wahed trustpilot",
        ),
    ),
    "betterment": Terms(
        aliases=("Betterment app", "Betterment Cash Reserve"),
        subreddits=("Betterment", "personalfinance", "Bogleheads", "financialindependence", "investing"),
        queries=(
            "Betterment withdrawal delay", "Betterment fees worth it", "Betterment tax loss harvesting problems",
            "leaving Betterment", "Betterment customer service", "Betterment vs Wealthfront",
        ),
    ),
    "sarwa": Terms(
        aliases=("Sarwa Invest", "Sarwa Trade", "Sarwa Save", "sarwa.co"),
        subreddits=("dubai", "UAE", "abudhabi", "DubaiPersonalFinance", "PersonalFinanceUAE"),
        queries=(
            "Sarwa review UAE", "Sarwa withdrawal problem", "Sarwa fees", "Sarwa halal portfolio review",
            "Sarwa vs Wahed", "Sarwa trustpilot",
        ),
    ),
    "wealthfront": Terms(
        aliases=("Wealthfront Cash Account", "Wealthfront app"),
        subreddits=("wealthfront", "personalfinance", "Bogleheads", "financialindependence", "investing"),
        queries=(
            "Wealthfront withdrawal delay", "Wealthfront fees worth it", "leaving Wealthfront",
            "Wealthfront customer service", "Wealthfront cash account problems",
        ),
    ),
    "musaffa": Terms(
        aliases=("Musaffa app", "Musaffa halal", "musaffa.com"),
        subreddits=("IslamicFinance", "MuslimLounge", "islam", "HalalInvesting"),
        queries=(
            "Musaffa review", "Musaffa halal stock screener accuracy", "Musaffa subscription worth it",
            "Musaffa app problems", "Musaffa vs Zoya", "Musaffa trustpilot",
        ),
    ),
}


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
