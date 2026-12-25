"""A digest of one competitor, after the reference project's `digest` command: top complaints, praise, feature requests
and opportunities, from recent store reviews (all ratings) and the complaints found elsewhere."""

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import Session, select

from .models import Complaint, StoreReview, TrackedApp
from .stores import STORES

MAX_LINES = 150
LINE_CHARS = 400
MIN_TEXT = 20

PROMPT = """You are a product analyst for Hyko.ai, a no-code AI agent builder. Below are recent reviews and complaints about the competitor {name}
(store reviews show their stars; other lines say where they were found).
Write it like a news desk. Give, in Markdown, these four sections, in this order. Start each section's heading with its
label, a colon, then a CNN-style headline for that section: short, present tense, active verbs, specific, no clickbait
and nothing the reviews don't back. For example "## Top complaints: Botched update locks users out of their accounts".
## Top complaints: <headline>
## Top praise: <headline>
## Feature requests: <headline>
## Opportunities for us: <headline>
(3 specific opportunities)
Under each heading, a numbered list. Open every point with a bold headline in the same style, then the detail.
Be specific, and say roughly how many reviews back each point.

{lines}"""


def aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def digest_prompt(session: Session, app: TrackedApp, days: int, now: Optional[datetime] = None) -> Optional[str]:
    """The prompt, or None when nothing recent was found. Only text, stars and where: never who wrote it."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    lines: list[tuple[datetime, str]] = []
    for review in session.exec(select(StoreReview).where(StoreReview.app_id == app.id)):
        if aware(review.review_date) >= since and len(review.text) > MIN_TEXT:
            store = "iOS" if review.store == "app_store" else "Android"
            title = f"{review.title} " if review.title else ""
            lines.append((aware(review.review_date), f"[{store} {review.rating} stars] {title}{review.text}"))
    for complaint in session.exec(select(Complaint).where(Complaint.app_id == app.id)):
        if complaint.source not in STORES and aware(complaint.posted_at) >= since and len(complaint.text) > MIN_TEXT:
            lines.append((aware(complaint.posted_at), f"[{complaint.source}] {complaint.text}"))
    if not lines:
        return None
    lines.sort(key=lambda line: line[0], reverse=True)
    return PROMPT.format(name=app.name, lines="\n".join(text[:LINE_CHARS] for _when, text in lines[:MAX_LINES]))
