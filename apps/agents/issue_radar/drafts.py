"""Turns what the agents found into work you can use: one AI call writes a first draft for an item, which you then edit.

- A content idea becomes a blog post (sections, each with the picture or animation that goes next to it) or a video
  script (scenes, each with its length in seconds, the voiceover, the words on screen and the animation). You choose the
  length: words for a post, seconds for a video.
  A content idea can also become a LinkedIn post (words).
- An issue a competitor's users report becomes a product brief for Hyko: the problem, the evidence, what to ask in
  interviews and the smallest feature to try.
- A Starter Pack organization becomes a first email to the organization's general contact.
- An event becomes a plan: why go, what to prepare and when, what to do after.

Only what the item says goes to the model: complaint text without who wrote it, interview notes without who said them,
and what an organization publishes about itself. Never a person's name, email or phone number.
"""

import json
import re
from dataclasses import dataclass
from typing import Any, Optional

from sqlmodel import Session, select

from . import settings
from .content import TOPICS
from .knowledge import app_rules
from .models import Complaint, ContentQuestion, Conference, Draft, InterviewNote, Issue, OutreachOrg, TrackedApp
from .settings import Settings

KINDS = ("content", "issue", "outreach", "conference")
FORMATS: dict[str, tuple[str, ...]] = {"content": ("blog", "video", "post"), "issue": ("brief",), "outreach": ("email",), "conference": ("plan",)}
DEFAULT_LENGTH = {"blog": 900, "video": 60, "post": 200}  # words for a blog or LinkedIn post, seconds for a video
LENGTHS = {"blog": (300, 3000), "video": (15, 600), "post": (60, 500)}
WORDS_PER_SECOND = 2.5  # a calm voiceover
COMPLAINTS_SHOWN = 15
TEXT_CHARS = 400

RULES = app_rules(Settings())  # before the team writes anything in About Hyko

BLOG = """{rules}

Write a blog post that answers this question for this audience.
Question: {question}
Idea for the post: {angle}
Audience: {audience}
Topic: {topic}

About {length} words in all. Answer with only a JSON object, no other text:
{{"title": "the post's title", "summary": "one sentence for search results and social posts",
"rows": [{{"heading": "the section's heading", "text": "the section's text, in plain paragraphs",
"visual": "the picture, chart or short animation that goes next to this section, described so a designer can make it"}}]}}
Four to eight sections. The first hooks the reader with the question; the last sums up and suggests one next step."""

VIDEO = """{rules}

Write a short video script that answers this question for this audience.
Question: {question}
Idea for the video: {angle}
Audience: {audience}
Topic: {topic}

The video lasts {length} seconds. A calm voiceover says about {words_per_second} words a second, so each scene's
voiceover must fit its length. Answer with only a JSON object, no other text:
{{"title": "the video's title", "summary": "one sentence for the description",
"rows": [{{"seconds": how long the scene lasts, a whole number, "voiceover": "what is said",
"on_screen": "the few words shown on screen", "animation": "what moves on screen: the motion graphic, chart or
illustration, described so an animator can make it"}}]}}
The scenes' seconds add up to {length}. Open with a hook in the first three seconds; end with one clear takeaway."""

POST = """{rules}

Write a LinkedIn post that answers this question for this audience, posted by someone on Hyko's team.
Question: {question}
Idea for the post: {angle}
Audience: {audience}
Topic: {topic}

About {length} words. A first line that makes the reader stop scrolling, short paragraphs, one concrete example, and
one question or next step at the end. No hashtag wall: at most three. Answer in plain text, the post only."""

BRIEF = """{rules}

Write a one-page product brief about this problem people have with AI agent builders and automation tools, for
Hyko's product team: what Hyko could build or do differently so its users never have it.
Issue: {title}
Complaints found: {count}, from {sources}, about {apps}.

What people wrote (a sample):
{complaints}

What people said in interviews:
{notes}

Answer in Markdown with these sections: "## The problem" (two or three sentences), "## Evidence" (what the complaints
show, with rough numbers), "## Who it hurts", "## What we need to learn", "## Questions to ask in interviews" (five,
numbered, open-ended), "## Smallest Hyko feature to try" and "## How we'll know it worked" (one or two measures).
Base every claim on the complaints and notes above; don't invent figures, and don't name the competitors in anything
meant for customers: this brief is internal."""

EMAIL = """{rules}

Write a short first email from Hyko to this organization, sent to its general contact address. Offer a free talk,
workshop or webinar for its members on building AI agents for their own work without code, and present the Hyko
Starter Pack (a 6-month guided cohort, at most 10 participants, aiming at 4 or more working agents; apply at
hyko.ai/starter-pack). Friendly and specific to them; under 160 words; no attachments promised.
Organization: {name} ({kind})
{school_label}: {school}
Where: {where}
What it says about itself: {size}
Why it fits: {why}

Answer in Markdown: a first line "Subject: ...", a blank line, then the email. Don't address a person by name: write
"Hello {name} team" or similar. Sign it "[Your name], Hyko". Leave [placeholders] for anything you don't know."""

PLAN = """{rules}

Write a plan for Hyko's team attending this event.
Event: {name}
When: {when}
Where: {where}
Topic: {topic}
About it: {summary}

Answer in Markdown with these sections: "## Why go" (two or three goals, measurable where possible), "## Who should go",
"## Before the event" (a checklist with how many weeks before each step is due), "## At the event" (what to do, who
to meet: kinds of people and organizations, not names), "## After the event" (follow-ups within a week) and
"## Costs to check" (items only, no prices you don't know)."""


STAGES = ("draft", "review", "ready", "published")
ORG_KIND_TEXT = {"starter": "an organization that gathers independent experts"}
ORG_SECTIONS = {"starter": "Starter Pack"}

REWRITE = """{rules}

You are editing one {part} of a {kind} titled "{title}". Rewrite only this {part}, following the instruction.
Instruction: {instruction}

The {part} before it, for context: {before}
The {part} to rewrite: {row}
The {part} after it, for context: {after}
{fit}
Answer with only a JSON object with the same fields as the {part} to rewrite, no other text."""


class DraftRefused(Exception):
    """The item can't be drafted: it doesn't exist, or the format doesn't fit it."""


@dataclass(frozen=True)
class Written:
    title: str
    body: dict[str, Any]


def clamp(fmt: str, length: Optional[int]) -> int:
    if fmt not in LENGTHS:
        return 0
    low, high = LENGTHS[fmt]
    return max(low, min(high, length or DEFAULT_LENGTH[fmt]))


def short(text: str, limit: int = TEXT_CHARS) -> str:
    return " ".join(text.split())[:limit]


def content_prompt(question: ContentQuestion, fmt: str, length: int, rules: str = RULES) -> str:
    template = {"blog": BLOG, "video": VIDEO, "post": POST}[fmt]
    topic = TOPICS[question.topic].label if question.topic in TOPICS else question.topic
    return template.format(
        rules=rules, question=question.question, angle=question.angle or "Answer the question clearly.",
        audience=question.audience, topic=topic, length=length, words_per_second=WORDS_PER_SECOND,
    )


def counted(found: dict[str, int]) -> str:
    return ", ".join(f"{name} ({count})" for name, count in sorted(found.items(), key=lambda pair: -pair[1])) or "none"


def issue_prompt(session: Session, issue: Issue, rules: str = RULES) -> str:
    complaints = session.exec(
        select(Complaint).where(Complaint.issue_id == issue.id).order_by(Complaint.severity.desc(), Complaint.found_at.desc())  # type: ignore[attr-defined]
    ).all()
    names = {app.id: app.name for app in session.exec(select(TrackedApp))}
    sources: dict[str, int] = {}
    apps: dict[str, int] = {}
    for complaint in complaints:
        sources[complaint.source] = sources.get(complaint.source, 0) + 1
        apps[names.get(complaint.app_id, "another app")] = apps.get(names.get(complaint.app_id, "another app"), 0) + 1
    sample = "\n".join(f"- ({complaint.source}) {short(complaint.summary or complaint.text)}" for complaint in complaints[:COMPLAINTS_SHOWN])
    notes = session.exec(select(InterviewNote).where(InterviewNote.issue_id == issue.id)).all()
    said = "\n".join(f"- {short(note.said)} (pain {note.pain} of 5)" for note in notes)  # never who said it
    return BRIEF.format(
        rules=rules, title=issue.title, count=len(complaints),
        sources=counted(sources), apps=counted(apps), complaints=sample or "- none saved", notes=said or "- none yet",
    )


def outreach_prompt(org: OutreachOrg, rules: str = RULES) -> str:
    return EMAIL.format(
        rules=rules, name=org.name, kind=ORG_KIND_TEXT.get(org.kind, "an organization"),
        school_label="What it is",
        school=org.school or "unknown", where=", ".join(part for part in (org.city, org.state) if part) or "unknown",
        size=short(org.size) or "nothing", why=short(org.why) or "it gathers independent experts",
    )


def event_when(event: Conference) -> str:
    """An event's dates as precise as they were announced: a year-only event's placeholder day is never shown."""
    if event.date_known == "month":
        return event.start_date.strftime("%B %Y") + " (exact days not announced)"
    if event.date_known == "year":
        return f"{event.start_date.year} (dates not announced)"
    return event.start_date.isoformat() + (f" to {event.end_date.isoformat()}" if event.end_date else "")


def conference_prompt(event: Conference, rules: str = RULES) -> str:
    when = event_when(event)
    return PLAN.format(
        rules=rules, name=event.name, when=when, where=", ".join(part for part in (event.city, event.country) if part),
        topic=event.topic or "unknown", summary=short(event.summary) or "nothing more",
    )


def json_object(reply: str) -> dict[str, Any]:
    try:
        found = json.loads(reply[reply.find("{") : reply.rfind("}") + 1])
    except json.JSONDecodeError as error:
        raise ValueError("The model's reply was not the table asked for. Try again.") from error
    if not isinstance(found, dict):
        raise ValueError("The model's reply was not the table asked for. Try again.")
    return found


def text_of(value: Any, limit: int = 4000) -> str:
    return str(value).strip()[:limit] if value is not None else ""


def blog_rows(rows: Any, keep_blank: bool = False) -> list[dict[str, str]]:
    """A post's sections, tidied. A section with anything in it is kept, even a heading or a visual alone (it's being
    written); an empty one is dropped,
    unless `keep_blank`, which keeps every slot so an index from the editor still points at the same section."""
    kept = []
    for row in rows if isinstance(rows, list) else []:
        section = row if isinstance(row, dict) else {}
        tidy = {"heading": text_of(section.get("heading"), 200), "text": text_of(section.get("text")), "visual": text_of(section.get("visual"), 600)}
        if keep_blank or tidy["heading"] or tidy["text"] or tidy["visual"]:
            kept.append(tidy)
    return kept


def seconds_of(value: Any) -> int:
    try:
        return max(1, min(600, round(float(value))))
    except (TypeError, ValueError):
        return 5


def video_rows(rows: Any, keep_blank: bool = False) -> list[dict[str, Any]]:
    """A script's scenes, tidied; an empty scene is dropped unless `keep_blank` (see blog_rows)."""
    kept = []
    for row in rows if isinstance(rows, list) else []:
        scene = row if isinstance(row, dict) else {}
        tidy = {
            "seconds": seconds_of(scene.get("seconds")), "voiceover": text_of(scene.get("voiceover"), 1500),
            "on_screen": text_of(scene.get("on_screen"), 200), "animation": text_of(scene.get("animation"), 600),
        }
        if keep_blank or tidy["voiceover"] or tidy["on_screen"] or tidy["animation"]:
            kept.append(tidy)
    return kept


def read_reply(fmt: str, reply: str, fallback_title: str) -> Written:
    """The draft in the model's reply: a table for a post or a video, Markdown for the rest."""
    if fmt in ("blog", "video"):
        found = json_object(reply)
        rows = blog_rows(found.get("rows")) if fmt == "blog" else video_rows(found.get("rows"))
        if not rows:
            raise ValueError("The model sent back an empty table. Try again.")
        return Written(text_of(found.get("title"), 200) or fallback_title, {"summary": text_of(found.get("summary"), 400), "rows": rows})
    text = reply.strip()
    if text.startswith("```"):
        text = re.sub(r"^```\w*\n?|```$", "", text).strip()
    if not text:
        raise ValueError("The model sent back an empty draft. Try again.")
    return Written(fallback_title, {"text": text[:12000]})


def prompt_for(session: Session, kind: str, item_id: int, fmt: str, length: int) -> tuple[str, str]:
    """The prompt and a title to fall back on. DraftRefused for an item that doesn't exist or a format that doesn't fit."""
    if kind not in FORMATS or fmt not in FORMATS[kind]:
        raise DraftRefused("That kind of draft doesn't fit this item.")
    rules = app_rules(settings.read(session))
    if kind == "content":
        question = session.get(ContentQuestion, item_id)
        if question is None:
            raise DraftRefused("No such content idea.")
        return content_prompt(question, fmt, length, rules), question.question
    if kind == "issue":
        issue = session.get(Issue, item_id)
        if issue is None:
            raise DraftRefused("No such issue.")
        return issue_prompt(session, issue, rules), f"Brief: {issue.title}"
    if kind == "outreach":
        org = session.get(OutreachOrg, item_id)
        if org is None:
            raise DraftRefused("No such organization.")
        return outreach_prompt(org, rules), f"Email to {org.name}"
    event = session.get(Conference, item_id)
    if event is None:
        raise DraftRefused("No such event.")
    return conference_prompt(event, rules), f"Plan for {event.name}"


def after_drafting(session: Session, kind: str, item_id: int) -> None:
    """A content idea someone writes up is no longer just new: it moves to Saved."""
    if kind == "content":
        question = session.get(ContentQuestion, item_id)
        if question is not None and question.status == "new":
            question.status = "saved"
            session.add(question)


def save_draft(session: Session, kind: str, item_id: int, fmt: str, length: int, written: Written) -> Draft:
    draft = Draft(kind=kind, item_id=item_id, format=fmt, length=length, title=written.title, body=json.dumps(written.body))
    session.add(draft)
    after_drafting(session, kind, item_id)
    session.commit()
    session.refresh(draft)
    return draft


def rewrite_prompt(draft: Draft, rows: list[dict[str, Any]], index: int, instruction: str, rules: str = RULES) -> str:
    """The prompt to rewrite one scene of a video or one section of a post, with its neighbours for context."""
    if draft.format not in ("blog", "video") or not 0 <= index < len(rows) or not any(rows[index].get(field) for field in ("voiceover", "on_screen", "animation", "heading", "text", "visual")):
        raise DraftRefused("There is no such part to rewrite.")
    part = "scene" if draft.format == "video" else "section"
    row = rows[index]
    fit = ""
    if draft.format == "video":
        seconds = seconds_of(row.get("seconds"))
        fit = f"The scene lasts {seconds} seconds: keep the voiceover to about {round(seconds * WORDS_PER_SECOND)} words. Keep \"seconds\" at {seconds} unless the instruction asks otherwise."
    return REWRITE.format(
        rules=rules, part=part, kind="short video script" if draft.format == "video" else "blog post", title=draft.title,
        instruction=short(instruction, 300) or "Make it clearer.", row=json.dumps(row),
        before=json.dumps(rows[index - 1]) if index > 0 else "none (this is the first)",
        after=json.dumps(rows[index + 1]) if index + 1 < len(rows) else "none (this is the last)", fit=fit,
    )


def rewritten_row(fmt: str, reply: str) -> dict[str, Any]:
    rows = video_rows([json_object(reply)]) if fmt == "video" else blog_rows([json_object(reply)])
    if not rows:
        raise ValueError("The model sent back an empty rewrite. Try again.")
    return rows[0]


def item_of(session: Session, draft: Draft) -> dict[str, str]:
    """What the draft was written from, to show next to it."""
    if draft.kind == "content":
        question = session.get(ContentQuestion, draft.item_id)
        if question is not None:
            topic = TOPICS[question.topic].label if question.topic in TOPICS else question.topic
            return {"label": question.question, "detail": f"{question.audience} · {topic}", "angle": question.angle, "url": question.url, "section": "Content ideas"}
    elif draft.kind == "issue":
        issue = session.get(Issue, draft.item_id)
        if issue is not None:
            return {"label": issue.title, "detail": "Issue", "angle": "", "url": "", "section": "Board"}
    elif draft.kind == "outreach":
        org = session.get(OutreachOrg, draft.item_id)
        if org is not None:
            where = ", ".join(part for part in (org.city, org.state) if part)
            return {"label": org.name, "detail": where, "angle": org.why, "url": org.url, "section": ORG_SECTIONS.get(org.kind, "Starter Pack")}
    else:
        event = session.get(Conference, draft.item_id)
        if event is not None:
            return {"label": event.name, "detail": event_when(event), "angle": event.summary, "url": event.url, "section": "Events board"}
    return {"label": "Removed item", "detail": "", "angle": "", "url": "", "section": ""}
