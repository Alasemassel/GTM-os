import json
from typing import Any, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlmodel import Session, select

from . import settings
from .board import MoveRefused, move_issue
from .db import get_session
from .issue_stats import EMPTY_CARD, card_stats
from .models import APP_STATUSES, COLUMNS, Issue, TrackedApp

router = APIRouter(prefix="/api")


@router.get("/health")
def health() -> dict:
    return {"ok": True}


@router.get("/settings")
def read_settings(session: Session = Depends(get_session)) -> dict:
    return settings.view(session)


@router.put("/settings")
def write_settings(changes: dict[str, Any] = Body(...), session: Session = Depends(get_session)) -> dict:
    try:
        settings.update(session, changes)
    except settings.InvalidSetting as refusal:
        raise HTTPException(422, str(refusal)) from refusal
    return settings.view(session)


AppKind = Literal["agent_builder", "automation"]


class AppCreate(BaseModel):
    name: str
    aliases: list[str] = []
    kind: AppKind = "agent_builder"
    starred: bool = False


class AppUpdate(BaseModel):
    name: Optional[str] = None
    aliases: Optional[list[str]] = None
    status: Optional[Literal["tracked", "suggested", "ignored"]] = None
    kind: Optional[AppKind] = None
    starred: Optional[bool] = None
    ios_id: Optional[str] = None  # empty: look it up by name again
    android_package: Optional[str] = None


def app_view(item: TrackedApp) -> dict:
    return {
        "id": item.id, "name": item.name, "aliases": json.loads(item.aliases), "status": item.status,
        "kind": item.kind, "starred": item.starred, "ios_id": item.ios_id, "android_package": item.android_package,
    }


def clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(422, "Enter an app name.")
    return name


def name_taken(session: Session, key: str, ignore_id: int | None = None) -> bool:
    found = session.exec(select(TrackedApp).where(TrackedApp.name_key == key)).first()
    return bool(found and found.id != ignore_id)


@router.get("/apps")
def list_apps(status: Optional[str] = None, session: Session = Depends(get_session)) -> list[dict]:
    query = select(TrackedApp).order_by(TrackedApp.starred.desc(), TrackedApp.id)
    if status:
        if status not in APP_STATUSES:
            raise HTTPException(422, "Unknown status.")
        query = query.where(TrackedApp.status == status)
    return [app_view(item) for item in session.exec(query)]


@router.post("/apps", status_code=201)
def add_app(body: AppCreate, session: Session = Depends(get_session)) -> dict:
    name = clean_name(body.name)
    if name_taken(session, name.lower()):
        raise HTTPException(409, f"{name} is already on the list.")
    item = TrackedApp(name=name, name_key=name.lower(), aliases=json.dumps(body.aliases), kind=body.kind, starred=body.starred)
    session.add(item)
    session.commit()
    session.refresh(item)
    return app_view(item)


@router.patch("/apps/{app_id}")
def change_app(app_id: int, body: AppUpdate, session: Session = Depends(get_session)) -> dict:
    item = session.get(TrackedApp, app_id)
    if not item:
        raise HTTPException(404, "App not found.")
    if body.name is not None:
        name = clean_name(body.name)
        if name_taken(session, name.lower(), ignore_id=item.id):
            raise HTTPException(409, f"{name} is already on the list.")
        item.name, item.name_key = name, name.lower()
    if body.aliases is not None:
        item.aliases = json.dumps(body.aliases)
    if body.status is not None:
        item.status = body.status
    if body.kind is not None:
        item.kind = body.kind
    if body.starred is not None:
        item.starred = body.starred
    if body.ios_id is not None:
        item.ios_id = body.ios_id.strip().removeprefix("id")
    if body.android_package is not None:
        item.android_package = body.android_package.strip()
    session.add(item)
    session.commit()
    session.refresh(item)
    return app_view(item)


@router.delete("/apps/{app_id}", status_code=204)
def remove_app(app_id: int, session: Session = Depends(get_session)) -> Response:
    item = session.get(TrackedApp, app_id)
    if not item:
        raise HTTPException(404, "App not found.")
    session.delete(item)
    session.commit()
    return Response(status_code=204)


class IssueUpdate(BaseModel):
    column: Optional[str] = None


def issue_view(issue: Issue) -> dict:
    return {
        "id": issue.id,
        "title": issue.title,
        "theme": issue.theme,
        "column": issue.column,
        "position": issue.position,
        "created_at": issue.created_at.isoformat(),
        "moved_at": issue.moved_at.isoformat(),
    }


@router.get("/issues")
def list_issues(column: Optional[str] = None, session: Session = Depends(get_session)) -> list[dict]:
    query = select(Issue).order_by(Issue.position, Issue.id)
    if column:
        if column not in COLUMNS:
            raise HTTPException(422, "Unknown column.")
        query = query.where(Issue.column == column)
    stats = card_stats(session)
    return [{**issue_view(item), **stats.get(item.id, EMPTY_CARD)} for item in session.exec(query)]


@router.patch("/issues/{issue_id}")
def change_issue(issue_id: int, body: IssueUpdate, session: Session = Depends(get_session)) -> dict:
    issue = session.get(Issue, issue_id)
    if not issue:
        raise HTTPException(404, "Issue not found.")
    try:
        if body.column is not None:
            move_issue(session, issue, body.column)
    except MoveRefused as refusal:
        session.rollback()
        raise HTTPException(422, str(refusal)) from refusal
    return issue_view(issue)
