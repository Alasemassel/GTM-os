"""Writing from keywords: title ideas for a keyword, and a first blog draft for a post in the content calendar.

Each is one AI call, made only when you press its button; nothing here runs on a schedule. The prompt carries what the
SEO dashboard knows about the keyword: where the site ranks, the close searches Google shows it for, and the questions
people ask on the forums. The draft lands in the post's body, meta title, meta description and slug, where the SEO
checklist in the hub checks it; you edit it from there.
"""

import json
import re
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import Session, select, update

from .agents.real import NotConfigured
from .agents.retry import DailyLimitReached, RateLimited
from .db import get_session
from .drafts import RULES, json_object, text_of
from .models import SeoPost, SeoTitleIdea, utcnow
from .routes_seo import current_site, terms_for
from .seo_hub import normal, one_keyword, post_view, title_view

router = APIRouter(prefix="/api/seo")

TITLES = 8
QUESTIONS_GIVEN = 6
RELATED_GIVEN = 8
DEFAULT_WORDS, MIN_WORDS, MAX_WORDS = 1200, 500, 3000
KINDS = ("guide", "how-to", "question", "comparison", "checklist", "list")

SEO_RULES = """Don't make up statistics, quotes, studies or sources: where a figure would help, write [source needed].
Don't claim certifications, customers or results for Hyko, and don't attack or give numbers about other tools."""

TITLES_PROMPT = """{rules}
{seo_rules}

Suggest {count} blog post titles that could rank on Google for the search "{keyword}".
Where the site ranks for it now: {rank}
Close searches Google shows the site for (search: position, impressions):
{related}
Questions people ask on forums about it:
{questions}

Each title targets the search, promises one clear answer and stays under 65 characters. Mix the kinds: a complete
guide, a how-to, a question answered, a comparison, a checklist and a list of mistakes. Build titles on the forum
questions where they fit, and use the close searches as other ways people say it.
Answer with only a JSON object, no other text:
{{"titles": [{{"title": "the title", "angle": "one sentence: what the post covers and who it is for",
"kind": "guide, how-to, question, comparison, checklist or list", "answers": ["forum questions it answers, copied exactly"]}}]}}"""

POST_PROMPT = """{rules}
{seo_rules}

Write a blog post for Hyko's website (hyko.ai) that can rank on Google for the search "{keyword}".
Title: {title}
What it covers: {angle}
Close searches to cover where they fit (search: position, impressions):
{related}
Questions people ask on forums, to answer in the post:
{questions}

About {length} words. Use "{keyword}" in the first 100 words and in at least one ## heading. One ## heading per main
point, ### under it when needed, short paragraphs, and a list where steps or criteria help. Near the end, add
"## Frequently asked questions" with each forum question above as a ### heading and a two or three sentence answer.
End with a short summary. Don't put the title in the body.
Answer with only a JSON object, no other text:
{{"title": "the post's title, with the search near the start", "meta_title": "under 60 characters, the search first",
"meta_description": "140 to 155 characters that answer the search", "slug": "short-lowercase-words-joined-by-hyphens",
"body": "the post in Markdown"}}"""


def listed(rows: list[str]) -> str:
    return "\n".join(f"- {row}" for row in rows) or "- none yet"


def rank_of(view: dict[str, Any]) -> str:
    if view["position"] is None:
        return "not shown on Google in the last 90 days"
    how = "for this exact search" if view["match"] == "exact" else "for close searches"
    return f"around position {view['position']:.0f} {how}, {view['impressions']} impressions in 90 days"


def context(session: Session, site: str, keyword: str) -> dict[str, Any]:
    view = one_keyword(session, site, keyword, QUESTIONS_GIVEN)
    return {
        "view": view,
        "rank": rank_of(view),
        "related": listed([f"{term['query']}: {term['position']:.0f}, {term['impressions']}" for term in view["related"][:RELATED_GIVEN]]),
        "questions": listed([question["question"] for question in view["questions"]]),
    }


def ask(request: Request, session: Session, prompt: str) -> dict[str, Any]:
    """One AI call, answered as a JSON object. Errors become the same HTTP answers drafts give."""
    try:
        reply = str(request.app.state.agent_factory(session).ask(prompt))
    except NotConfigured as error:
        raise HTTPException(422, str(error)) from error
    except (DailyLimitReached, RateLimited) as error:
        raise HTTPException(429, str(error)) from error
    except Exception as error:
        raise HTTPException(502, f"The model could not answer: {str(error)[:200]}") from error
    try:
        return json_object(reply)
    except ValueError as error:
        raise HTTPException(502, str(error)) from error


def slug_of(text: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", text.lower())).strip("-")[:80]


# Title ideas


class TitlesRequest(BaseModel):
    keyword: str = Field(min_length=1, max_length=120)


@router.post("/keywords/titles")
def suggest_titles(body: TitlesRequest, request: Request, session: Session = Depends(get_session)) -> list[dict]:
    """Title ideas for a keyword. New ideas replace the old ones not yet picked; picked ones stay with their post."""
    keyword = normal(body.keyword)
    if not keyword:
        raise HTTPException(422, "Type a keyword.")
    known = context(session, current_site(request, session), keyword)
    asked = {question["question"] for question in known["view"]["questions"]}
    found = ask(request, session, TITLES_PROMPT.format(
        rules=RULES, seo_rules=SEO_RULES, count=TITLES, keyword=keyword, rank=known["rank"], related=known["related"], questions=known["questions"],
    ))
    rows = found.get("titles")
    ideas = []
    seen: set[str] = set()
    for row in rows if isinstance(rows, list) else []:
        title = text_of(row.get("title"), 200) if isinstance(row, dict) else ""
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        kind = text_of(row.get("kind"), 20).lower()
        answers = [text_of(one, 300) for one in row.get("answers") or [] if text_of(one, 300) in asked] if isinstance(row.get("answers"), list) else []
        ideas.append(SeoTitleIdea(keyword=keyword, title=title, angle=text_of(row.get("angle"), 400), kind=kind if kind in KINDS else "", answers=json.dumps(answers)))
    if not ideas:
        raise HTTPException(502, "The model sent back no titles. Try again.")
    for old in session.exec(select(SeoTitleIdea).where(SeoTitleIdea.keyword == keyword, SeoTitleIdea.post_id == None)).all():  # noqa: E711
        session.delete(old)
    session.add_all(ideas[:TITLES])
    session.commit()
    kept = session.exec(select(SeoTitleIdea).where(SeoTitleIdea.keyword == keyword).order_by(SeoTitleIdea.id)).all()  # type: ignore[arg-type]
    return [title_view(idea) for idea in kept]


@router.post("/titles/{title_id}/post", status_code=201)
def plan_title(title_id: int, request: Request, session: Session = Depends(get_session)) -> dict:
    """Pick a title: it becomes an idea in the content calendar, aimed at its keyword. No AI call."""
    idea = session.get(SeoTitleIdea, title_id)
    if idea is None:
        raise HTTPException(404, "That title idea is gone. Suggest titles again.")
    if idea.post_id is not None and session.get(SeoPost, idea.post_id) is not None:
        post = session.get(SeoPost, idea.post_id)
    else:
        post = SeoPost(title=idea.title, keyword=idea.keyword, slug=slug_of(idea.title), status="idea", notes=idea.angle)
        session.add(post)
        session.commit()
        session.refresh(post)
        idea.post_id = post.id
        session.add(idea)
        session.commit()
    return post_view(post, terms_for(request, session))  # type: ignore[arg-type]


@router.delete("/titles/{title_id}", status_code=204)
def drop_title(title_id: int, session: Session = Depends(get_session)) -> None:
    idea = session.get(SeoTitleIdea, title_id)
    if idea is not None:
        session.delete(idea)
        session.commit()


# Blog drafts


class WriteRequest(BaseModel):
    length: Optional[int] = Field(default=None, ge=1, le=10000)  # words
    replace: bool = False  # write over a body that's already there


@router.post("/posts/{post_id}/write")
def write_post(post_id: int, body: WriteRequest, request: Request, session: Session = Depends(get_session)) -> dict:
    """One AI call writes the post's first draft: body, meta title, meta description and, if empty, the slug."""
    post = session.get(SeoPost, post_id)
    if post is None:
        raise HTTPException(404, "No such post.")
    if post.body.strip() and not body.replace:
        raise HTTPException(409, "This post already has a draft. Rewriting it replaces what you wrote.")
    read_body, read_at = post.body, post.updated_at  # what the model writes over; a save meanwhile wins (below)
    keyword = normal(post.keyword) or normal(post.title)
    known = context(session, current_site(request, session), keyword)
    idea = session.exec(select(SeoTitleIdea).where(SeoTitleIdea.post_id == post.id)).first()
    angle = (idea.angle if idea else "") or post.notes.strip() or f"Answer the search \u201c{keyword}\u201d completely for someone who wants AI agents to take work off their plate."
    length = max(MIN_WORDS, min(MAX_WORDS, body.length or DEFAULT_WORDS))
    found = ask(request, session, POST_PROMPT.format(
        rules=RULES, seo_rules=SEO_RULES, keyword=keyword, title=post.title, angle=angle, related=known["related"],
        questions=known["questions"], length=length,
    ))
    text = text_of(found.get("body"), 200_000)
    if not text:
        raise HTTPException(502, "The model sent back an empty post. Try again.")
    changes = {
        "body": text,
        "meta_title": text_of(found.get("meta_title"), 200) or post.meta_title,
        "meta_description": text_of(found.get("meta_description"), 400) or post.meta_description,
        "slug": post.slug or slug_of(text_of(found.get("slug"), 200) or post.title),
        "keyword": post.keyword or keyword,
        "status": "drafting" if post.status in ("idea", "planned") else post.status,
        "updated_at": utcnow(),
    }
    # Written only if the post is still as it was read: a save from the editor or another tab while the model wrote wins.
    saved = session.exec(  # type: ignore[call-overload]
        update(SeoPost).where(SeoPost.id == post.id, SeoPost.body == read_body, SeoPost.updated_at == read_at).values(**changes)
    )
    session.commit()
    if saved.rowcount != 1:
        raise HTTPException(409, "This post changed while the draft was being written, so your saved text was kept. Write it again to replace it.")
    session.refresh(post)
    return post_view(post, terms_for(request, session), body=True)
