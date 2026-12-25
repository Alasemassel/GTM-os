"""What every writer knows about Hyko: its stage and the facts the team keeps in GTM OS (Integrations → Agents).

`app_rules(settings)` is the block each drafting prompt starts with. With no facts written there it falls back to the
ones published on hyko.ai (gtm/ICP.md), so a script can't claim something Hyko doesn't do.
"""

from .settings import Settings

MAX_LINES = 40
LINE_CHARS = 240

PRODUCT = "Hyko.ai"
ABOUT = (
    "Hyko.ai is a no-code AI agent builder by Bigmama technology. You teach an agent a task in plain language in "
    "Learning mode, like a junior freshly hired, then switch it to Working Mode. For professionals, teams and enterprises."
)
# Published on hyko.ai and hyko.ai/starter-pack (gtm/ICP.md); used when the team has written no list of its own.
DOES = (
    "Learning mode: teach an agent a task in plain language, then switch it to Working Mode",
    "Hyko Browser: every agent gets a full browser in a secure environment",
    "Integrations connected in a few clicks, with no API keys to hunt down (Gmail, Sheets, Drive, Notion, Outlook, Linear, GitHub, Airtable, Stripe, Zapier, Make and more)",
    "Hyko Brain: the team's knowledge as one memory",
    "Human in the loop: you approve before anything sends",
    "Self-hosting on AWS, GCP, Azure, your VPC, on-prem or air-gapped",
    "Models from Google, Anthropic, OpenAI and DeepSeek, with no lock-in",
    "A Free plan to start; Pro at 60 EUR per user per month",
    "The Starter Pack: a 6-month guided cohort of at most 10 people, aiming at 4 or more working agents",
)
DOESNT = (
    "Hyko holds no certification you may name (no SOC 2, ISO 27001, HDS or similar)",
    "Hyko is not a developer framework: no code is needed",
)

STAGE_RULES = {
    "pre_launch": (
        "Hyko has not launched yet. Never say or suggest that people can sign up or use it today. Speak of Hyko in the "
        "future tense. Any call to action is to join the waitlist{link}."
    ),
    "launched": (
        "Hyko is live: people can start free today. Speak of what Hyko does in the present tense. Any call to action is "
        "to start free or book a demo{link}."
    ),
}


def facts(text: str) -> list[str]:
    """One fact per line; bullets and blank lines dropped."""
    found = [line.strip().lstrip("-*•·").strip()[:LINE_CHARS] for line in text.splitlines()]
    return [line for line in found if line][:MAX_LINES]


def app_rules(settings: Settings) -> str:
    parts = [f"{ABOUT} You write for {PRODUCT}."]
    if settings.app_about:
        parts.append(f"About Hyko, in the team's own words: {settings.app_about[:1500]}")
    parts.append(STAGE_RULES[settings.app_stage].format(link=f" at {settings.app_link}" if settings.app_link else " at hyko.ai"))
    does = facts(settings.app_does) or list(DOES)
    parts.append(
        "What Hyko does. Mention Hyko's features only from this list, in your own words, and claim nothing beyond it:\n"
        + "\n".join(f"- {fact}" for fact in does)
    )
    doesnt = [*DOESNT, *facts(settings.app_doesnt)]
    parts.append("What Hyko does not do. Never say or suggest that it does:\n" + "\n".join(f"- {fact}" for fact in doesnt))
    parts.append(
        "Never invent prices, customers, partners, certifications, user numbers, results or dates about Hyko. Never "
        "attack a competitor or give numbers about one: say what Hyko does, not what others lack. Results people got "
        "are theirs, not a promise."
    )
    return "\n\n".join(parts)
