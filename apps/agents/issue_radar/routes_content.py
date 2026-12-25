"""The content agent's routes: edit the audiences, search for the questions they ask, and sort the questions found."""

import io
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, field_validator
from sqlmodel import Session, func, select

from . import csv_safe
from .content import STATUSES, TOPICS, ensure_audiences, run_content_search
from .db import get_session
from .hibernate import refuse_if_hibernated
from .models import Audience, ContentQuestion, ContentSearch
from .search_job import begin, in_background, request_stop

router = APIRouter(prefix="/api/content")

TopicKey = Literal["ai_agents", "automation", "sovereignty"]
Status = Literal["new", "saved", "used", "dismissed"]
MAX_AUDIENCES = 20


class AudienceBody(BaseModel):
    name: str
    description: str = ""
    keywords: str = ""

    @field_validator("name")
    @classmethod
    def named(cls, name: str) -> str:
        name = " ".join(name.split())
        if not name:
            raise ValueError("Give the audience a name.")
        if len(name) > 60 or "," in name:
            raise ValueError("Keep the name under 60 characters, without commas.")
        return name

    @field_validator("description", "keywords")
    @classmethod
    def short(cls, text: str) -> str:
        return " ".join(text.split())[:400]


class SearchRequest(BaseModel):
    audiences: list[int]
    topics: list[TopicKey]


class StatusUpdate(BaseModel):
    status: Status


def audience_view(audience: Audience) -> dict:
    return {"id": audience.id, "name": audience.name, "description": audience.description, "keywords": audience.keywords}


def search_view(search: ContentSearch, names: dict[int, str]) -> dict:
    ids = [int(part) for part in search.audiences.split(",") if part.strip().isdigit()]
    return {
        "id": search.id, "started_at": search.started_at.isoformat(), "finished_at": search.finished_at.isoformat() if search.finished_at else None,
        "audiences": [names.get(audience_id, "Removed audience") for audience_id in ids],
        "topics": [key for key in search.topics.split(",") if key in TOPICS], "status": search.status,
        "total": search.total, "done": search.done, "note": search.note, "error": search.error,
    }


def question_view(question: ContentQuestion) -> dict:
    return {
        "id": question.id, "question": question.question, "angle": question.angle, "audience": question.audience, "topic": question.topic,
        "url": question.url, "source_title": question.source_title, "posted": question.posted, "seen": question.seen,
        "status": question.status, "found_at": question.found_at.isoformat(), "last_seen_at": question.last_seen_at.isoformat(),
    }


def names_of(session: Session) -> dict[int, str]:
    return {audience.id: audience.name for audience in session.exec(select(Audience)).all() if audience.id is not None}


@router.get("/topics")
def topics() -> list[dict]:
    return [{"key": topic.key, "label": topic.label} for topic in TOPICS.values()]


@router.get("/audiences")
def audiences(session: Session = Depends(get_session)) -> list[dict]:
    return [audience_view(audience) for audience in ensure_audiences(session)]


def unique_name(session: Session, name: str, audience_id: Optional[int] = None) -> None:
    taken = session.exec(select(Audience).where(func.lower(Audience.name) == name.lower())).first()
    if taken is not None and taken.id != audience_id:
        raise HTTPException(409, f"There is already an audience called {taken.name}.")


@router.post("/audiences", status_code=201)
def add_audience(body: AudienceBody, session: Session = Depends(get_session)) -> dict:
    current = ensure_audiences(session)
    if len(current) >= MAX_AUDIENCES:
        raise HTTPException(409, f"You can have up to {MAX_AUDIENCES} audiences.")
    unique_name(session, body.name)
    audience = Audience(name=body.name, description=body.description, keywords=body.keywords, position=len(current))
    session.add(audience)
    session.commit()
    session.refresh(audience)
    return audience_view(audience)


def audience_or_404(session: Session, audience_id: int) -> Audience:
    audience = session.get(Audience, audience_id)
    if audience is None:
        raise HTTPException(404, "No such audience.")
    return audience


@router.patch("/audiences/{audience_id}")
def edit_audience(audience_id: int, body: AudienceBody, session: Session = Depends(get_session)) -> dict:
    """A new name carries over to the questions already found for the audience."""
    audience = audience_or_404(session, audience_id)
    unique_name(session, body.name, audience_id)
    if body.name != audience.name:
        for question in session.exec(select(ContentQuestion).where(ContentQuestion.audience == audience.name)).all():
            question.audience = body.name
            session.add(question)
    audience.name, audience.description, audience.keywords = body.name, body.description, body.keywords
    session.add(audience)
    session.commit()
    session.refresh(audience)
    return audience_view(audience)


@router.delete("/audiences/{audience_id}", status_code=204)
def remove_audience(audience_id: int, session: Session = Depends(get_session)) -> Response:
    """The questions already found for it stay, under its name."""
    audience = audience_or_404(session, audience_id)
    if len(ensure_audiences(session)) <= 1:
        raise HTTPException(409, "Keep at least one audience.")
    session.delete(audience)
    session.commit()
    return Response(status_code=204)


def search_in_background(app, search_id: int) -> None:
    in_background(app, ContentSearch, search_id, lambda session, search, should_stop: run_content_search(session, app.state.finder_factory(session), search, should_stop))


@router.post("/searches", status_code=202)
def start_search(body: SearchRequest, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)) -> dict:
    refuse_if_hibernated(session, "content")
    known = [audience.id for audience in ensure_audiences(session)]
    chosen = [audience_id for audience_id in known if audience_id in body.audiences]
    topics_chosen = [key for key in TOPICS if key in body.topics]
    if not chosen:
        raise HTTPException(422, "Choose at least one audience.")
    if not topics_chosen:
        raise HTTPException(422, "Choose at least one topic.")
    search = begin(session, ContentSearch(audiences=",".join(str(audience_id) for audience_id in chosen), topics=",".join(topics_chosen)),
                   "A question search is already running.")
    background.add_task(search_in_background, request.app, search.id)
    return search_view(search, names_of(session))


@router.post("/searches/{search_id}/stop", status_code=202)
def stop_search(search_id: int, request: Request, session: Session = Depends(get_session)) -> dict:
    return search_view(request_stop(request.app, session.get(ContentSearch, search_id)), names_of(session))


@router.get("/searches")
def list_searches(session: Session = Depends(get_session)) -> list[dict]:
    searches = session.exec(select(ContentSearch).order_by(ContentSearch.id.desc()).limit(20)).all()
    names = names_of(session)
    ids = [search.id for search in searches]
    counted = (
        dict(session.exec(select(ContentQuestion.search_id, func.count(ContentQuestion.id)).where(ContentQuestion.search_id.in_(ids)).group_by(ContentQuestion.search_id)).all())
        if ids
        else {}
    )
    return [{**search_view(search, names), "new_questions": counted.get(search.id, 0)} for search in searches]


def chosen_questions(session: Session, audience: Optional[str], topic: Optional[str], status: Optional[str]) -> list[ContentQuestion]:
    query = select(ContentQuestion).where(ContentQuestion.url.like("http%"), ContentQuestion.url.not_like("%.invalid/%"))
    if audience:
        query = query.where(ContentQuestion.audience == audience)
    if topic:
        query = query.where(ContentQuestion.topic == topic)
    if status:
        query = query.where(ContentQuestion.status == status)
    else:
        query = query.where(ContentQuestion.status != "dismissed")
    return list(session.exec(query.order_by(ContentQuestion.seen.desc(), ContentQuestion.last_seen_at.desc(), ContentQuestion.id.desc()).limit(1000)).all())


@router.get("/questions.csv")  # before /questions/{id}
def questions_csv(
    audience: Optional[str] = None, topic: Optional[TopicKey] = None, status: Optional[Status] = None, session: Session = Depends(get_session)
) -> Response:
    out = io.StringIO()
    writer = csv_safe.writer(out, lineterminator="\n")
    writer.writerow(["question", "content_idea", "audience", "topic", "times_found", "status", "source", "url"])
    for question in chosen_questions(session, audience, topic, status):
        writer.writerow([
            question.question, question.angle, question.audience, TOPICS[question.topic].label if question.topic in TOPICS else question.topic,
            question.seen, question.status, question.source_title, question.url,
        ])
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="content-ideas.csv"'})


@router.get("/questions")
def questions(
    audience: Optional[str] = None, topic: Optional[TopicKey] = None, status: Optional[Status] = None, session: Session = Depends(get_session)
) -> dict:
    counts = dict(
        session.exec(
            select(ContentQuestion.status, func.count(ContentQuestion.id))
            .where(ContentQuestion.url.like("http%"), ContentQuestion.url.not_like("%.invalid/%"))
            .group_by(ContentQuestion.status)
        ).all()
    )
    return {
        "questions": [question_view(question) for question in chosen_questions(session, audience, topic, status)],
        "counts": {name: counts.get(name, 0) for name in STATUSES},
    }


@router.patch("/questions/{question_id}")
def mark_question(question_id: int, body: StatusUpdate, session: Session = Depends(get_session)) -> dict:
    question = session.get(ContentQuestion, question_id)
    if question is None:
        raise HTTPException(404, "No such question.")
    question.status = body.status
    session.add(question)
    session.commit()
    session.refresh(question)
    return question_view(question)
