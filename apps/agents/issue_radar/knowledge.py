"""What every writer knows about Wasat: its launch stage and the facts the team keeps in Settings → About Wasat.

`app_rules(settings)` is the block each drafting prompt starts with. With no facts written yet it forbids naming any
Wasat feature at all, so a script can't claim something Wasat doesn't do.
"""

from .settings import Settings

MAX_LINES = 40
LINE_CHARS = 240

STAGE_RULES = {
    "pre_launch": (
        "Wasat has not launched yet. Never say or suggest that people can download Wasat, sign up, open or fund an "
        "account, or use it today, and never describe using it as if it already happens. Speak of Wasat in the future "
        "tense (\"Wasat is building...\", \"when Wasat launches\"). Any call to action is to join the waitlist{link}."
    ),
    "launched": (
        "Wasat is live in the US: people can download it and open an account today. Speak of what Wasat does in the "
        "present tense. Any call to action is to download Wasat{link}."
    ),
}


def facts(text: str) -> list[str]:
    """One fact per line; bullets and blank lines dropped."""
    found = [line.strip().lstrip("-*•·").strip()[:LINE_CHARS] for line in text.splitlines()]
    return [line for line in found if line][:MAX_LINES]


def app_rules(settings: Settings) -> str:
    parts = ["Wasat is a halal investing app in the US. You write for Wasat."]
    if settings.app_about:
        parts.append(f"About Wasat, in the team's own words: {settings.app_about[:1500]}")
    parts.append(STAGE_RULES[settings.app_stage].format(link=f" at {settings.app_link}" if settings.app_link else ""))
    does = facts(settings.app_does)
    if does:
        parts.append(
            "What Wasat does. Mention Wasat's features only from this list, in your own words, and claim nothing "
            "beyond it:\n" + "\n".join(f"- {fact}" for fact in does)
        )
    else:
        parts.append("You don't know Wasat's features: never name a Wasat feature, product, portfolio, price or promise.")
    doesnt = facts(settings.app_doesnt)
    if doesnt:
        parts.append("What Wasat does not do. Never say or suggest that it does:\n" + "\n".join(f"- {fact}" for fact in doesnt))
    parts.append(
        "Never invent prices, fees, returns, partners, licences, user numbers or dates about Wasat. This is education, "
        "not financial or religious advice: where scholars differ, say so instead of giving a ruling, and never promise returns."
    )
    return "\n\n".join(parts)
