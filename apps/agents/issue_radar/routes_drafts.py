"""Drafts: turn an item an agent found into a blog post, a video script, a brief, an email or a plan, then edit it."""

import json
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from .agents.real import NotConfigured
from .agents.retry import DailyLimitReached, RateLimited
from . import settings
from .db import get_session
from .drafts import (
    DraftRefused, blog_rows, clamp, item_of, prompt_for, read_reply, rewrite_prompt, rewritten_row, save_draft, text_of, video_rows,
)
from .knowledge import app_rules
from .models import Draft, utcnow

router = APIRouter(prefix="/api/drafts")

Kind = Literal["content", "issue", "outreach", "conference"]
Format = Literal["blog", "video", "post", "brief", "email", "plan"]
Stage = Literal["draft", "review", "ready", "published"]


class DraftRequest(BaseModel):
    kind: Kind
    item_id: int
    format: Format
    length: Optional[int] = Field(default=None, ge=1, le=5000)  # words for a post, seconds for a video


class DraftEdit(BaseModel):
    title: Optional[str] = None
    summary: Optional[str] = None
    rows: Optional[list[dict[str, Any]]] = None
    text: Optional[str] = None
    length: Optional[int] = Field(default=None, ge=1, le=5000)
    stage: Optional[Stage] = None


class RewriteRequest(BaseModel):
    """Rewrite one scene or section. `rows` are the rows as they are on screen, edits not yet saved included."""

    index: int = Field(ge=0)
    instruction: str = Field(default="", max_length=300)
    rows: list[dict[str, Any]]


def draft_view(draft: Draft) -> dict:
    try:
        body = json.loads(draft.body)
    except ValueError:
        body = {}
    return {
        "id": draft.id, "kind": draft.kind, "item_id": draft.item_id, "format": draft.format, "length": draft.length,
        "title": draft.title, "stage": draft.stage, "summary": body.get("summary", ""), "rows": body.get("rows", []), "text": body.get("text", ""),
        "created_at": draft.created_at.isoformat(), "updated_at": draft.updated_at.isoformat(),
    }


@router.get("")
def list_drafts(kind: Optional[Kind] = None, item_id: Optional[int] = None, session: Session = Depends(get_session)) -> list[dict]:
    query = select(Draft)
    if kind:
        query = query.where(Draft.kind == kind)
    if item_id is not None:
        query = query.where(Draft.item_id == item_id)
    return [draft_view(draft) for draft in session.exec(query.order_by(Draft.id.desc()).limit(200)).all()]  # type: ignore[union-attr]


@router.post("", status_code=201)
def make_draft(body: DraftRequest, request: Request, session: Session = Depends(get_session)) -> dict:
    """One AI call writes the first draft."""
    length = clamp(body.format, body.length)
    try:
        prompt, fallback = prompt_for(session, body.kind, body.item_id, body.format, length)
    except DraftRefused as refusal:
        raise HTTPException(404 if "No such" in str(refusal) else 422, str(refusal)) from refusal
    try:
        reply = str(request.app.state.agent_factory(session).ask(prompt))
    except NotConfigured as error:
        raise HTTPException(422, str(error)) from error
    except (DailyLimitReached, RateLimited) as error:
        raise HTTPException(429, str(error)) from error
    except Exception as error:
        raise HTTPException(502, f"The model could not write the draft: {str(error)[:200]}") from error
    try:
        written = read_reply(body.format, reply, fallback)
    except ValueError as error:
        raise HTTPException(502, str(error)) from error
    return draft_view(save_draft(session, body.kind, body.item_id, body.format, length, written))


def draft_or_404(session: Session, draft_id: int) -> Draft:
    draft = session.get(Draft, draft_id)
    if draft is None:
        raise HTTPException(404, "No such draft.")
    return draft


@router.patch("/{draft_id}")
def edit_draft(draft_id: int, edit: DraftEdit, session: Session = Depends(get_session)) -> dict:
    draft = draft_or_404(session, draft_id)
    body = json.loads(draft.body or "{}")
    if edit.title is not None:
        draft.title = text_of(edit.title, 200)
    if edit.summary is not None:
        body["summary"] = text_of(edit.summary, 400)
    if edit.rows is not None:
        body["rows"] = video_rows(edit.rows) if draft.format == "video" else blog_rows(edit.rows)
    if edit.text is not None:
        body["text"] = edit.text[:12000]
    if edit.length is not None:
        draft.length = clamp(draft.format, edit.length)
    if edit.stage is not None:
        draft.stage = edit.stage
    draft.body = json.dumps(body)
    draft.updated_at = utcnow()
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft_view(draft)


@router.get("/{draft_id}")
def one_draft(draft_id: int, session: Session = Depends(get_session)) -> dict:
    """A draft with what it was written from."""
    draft = draft_or_404(session, draft_id)
    return {**draft_view(draft), "item": item_of(session, draft)}


@router.post("/{draft_id}/rewrite")
def rewrite_part(draft_id: int, body: RewriteRequest, request: Request, session: Session = Depends(get_session)) -> dict:
    """One AI call rewrites one scene or section. Nothing is saved: the editor puts it in place and saves with the rest."""
    draft = draft_or_404(session, draft_id)
    # Every slot kept, blank ones too, so the index points at the part the editor showed.
    rows = video_rows(body.rows, keep_blank=True) if draft.format == "video" else blog_rows(body.rows, keep_blank=True)
    try:
        prompt = rewrite_prompt(draft, rows, body.index, body.instruction, app_rules(settings.read(session)))
    except DraftRefused as refusal:
        raise HTTPException(422, str(refusal)) from refusal
    try:
        reply = str(request.app.state.agent_factory(session).ask(prompt))
    except NotConfigured as error:
        raise HTTPException(422, str(error)) from error
    except (DailyLimitReached, RateLimited) as error:
        raise HTTPException(429, str(error)) from error
    except Exception as error:
        raise HTTPException(502, f"The model could not rewrite it: {str(error)[:200]}") from error
    try:
        return {"row": rewritten_row(draft.format, reply)}
    except ValueError as error:
        raise HTTPException(502, str(error)) from error


@router.delete("/{draft_id}", status_code=204)
def remove_draft(draft_id: int, session: Session = Depends(get_session)) -> Response:
    session.delete(draft_or_404(session, draft_id))
    session.commit()
    return Response(status_code=204)
