"""Search volume: how many people search Google each month for a topic, from a keyword tool, so Content priorities can
score topics on real demand instead of the forum estimate.

Two steps, each run only when you press its button on the SEO dashboard:
1. Name search phrases: forum questions are whole sentences nobody types word for word, so the AI names 1 to 3 short
   searches for each one ("How do I automate my invoices?" -> "automate invoices"). One AI call covers QUESTIONS_PER_PROMPT questions.
2. Get search volumes: Google Ads' average monthly searches for every phrase the topics use, plus the keywords you
   track, through DataForSEO on Firecrawl Alexandria, paid with the Firecrawl key already in Settings. One call counts
   up to BATCH phrases for CREDITS_PER_CALL Firecrawl credits, whatever the number. Phrases looked up in the last
   FRESH_DAYS are not looked up again: Google updates these numbers once a month.
"""

import logging
import re
from datetime import timedelta
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, select

from . import settings as settings_module
from . import usage
from .db import get_session
from .models import ContentQuestion, SeoKeyword, SeoQuestionPhrase, SeoVolume, utcnow
from .priorities import Volumes, countable
from .drafts import text_of

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/seo")

ALEXANDRIA_URL = "https://api.firecrawl.dev/v2/scrape"
PROVIDER, CAPABILITY = "dataforseo", "keywords/search-volume"
LOCATION, LOCATION_CODE, LANGUAGE = "United States", 2840, "en"
BATCH = 1000  # phrases per call, the most DataForSEO takes
CREDITS_PER_CALL = 38  # Firecrawl credits per call, whatever the number of phrases
FRESH_DAYS = 30
PHRASES_PER_QUESTION = 3
QUESTIONS_PER_PROMPT = 40
MAX_PROMPTS = 8  # AI calls per press of the button
FIRECRAWL_BILLING = "https://www.firecrawl.dev/app/usage"

PHRASES_PROMPT = """For each forum question below, give 1 to {most} short Google searches that someone in the US would type
to find the answer. Use the words people really search with: 2 to 6 words, lower case, no punctuation, no brand or
company names. Boil the question down to its topic instead of repeating it: "How can I get AI to do my weekly report?"
becomes "automate weekly report" and "ai weekly report". Give different searches, not the same words reordered.
Questions:
{questions}
Answer with only a JSON object, no other text, keyed by the question's number:
{{"phrases": {{"1": ["first search", "second search"], "2": ["..."]}}}}"""


class VolumeError(Exception):
    """The keyword tool couldn't answer; the message says why, in words for the person pressing the button."""


def clean(phrase: Any) -> str:
    """A phrase as stored: lower case, letters, digits and single spaces (DataForSEO rejects most symbols)."""
    text = re.sub(r"[^a-z0-9' ]+", " ", str(phrase or "").lower().replace("&", " and "))
    return " ".join(text.replace("'", "").split())


def active_questions(session: Session) -> list[ContentQuestion]:
    """The forum questions Content priorities ranks, most asked first."""
    rows = session.exec(
        select(ContentQuestion).where(
            ContentQuestion.status.in_(("new", "saved")),  # type: ignore[attr-defined]
            ContentQuestion.url.like("http%"), ContentQuestion.url.not_like("%.invalid/%"),  # type: ignore[union-attr]
        )
    ).all()
    return sorted(rows, key=lambda question: (-question.seen, question.id or 0))


def load(session: Session) -> Volumes:
    """Every phrase named for a question and every number looked up, for priorities.build."""
    volumes = Volumes()
    for row in session.exec(select(SeoQuestionPhrase).order_by(SeoQuestionPhrase.id)).all():  # type: ignore[arg-type]
        volumes.phrases.setdefault(row.question_id, []).append(row.phrase)
    for row in session.exec(select(SeoVolume)).all():
        volumes.searches[row.phrase] = row.searches
    return volumes


# Looking volumes up


def records_in(value: Any) -> list[dict[str, Any]]:
    """Every keyword record anywhere in a reply: Firecrawl may hand them back as records, or inside DataForSEO's tasks."""
    if isinstance(value, dict):
        if "keyword" in value and "search_volume" in value:
            return [value]
        return [record for item in value.values() for record in records_in(item)]
    if isinstance(value, list):
        return [record for item in value for record in records_in(item)]
    return []


def credits_in(value: Any) -> Optional[float]:
    if isinstance(value, dict):
        for key in ("creditsUsed", "credits_used", "credits"):
            if isinstance(value.get(key), (int, float)) and not isinstance(value.get(key), bool):
                return float(value[key])
        for item in value.values():
            found = credits_in(item)
            if found is not None:
                return found
    if isinstance(value, list):
        for item in value:
            found = credits_in(item)
            if found is not None:
                return found
    return None


def error_of(result: dict[str, Any]) -> str:
    error = result.get("error")
    if not error:
        return ""
    if isinstance(error, dict):
        text = str(error.get("message") or error.get("code") or error)
        link = error.get("url") or error.get("dashboardUrl") or error.get("terms_url")
        return f"{text} {link}" if link else text
    return str(error)


def lookup(api_key: str, phrases: list[str]) -> tuple[dict[str, Optional[int]], float]:
    """Monthly searches for up to BATCH phrases in one call, and the Firecrawl credits it cost. A phrase with no number
    in Google's data comes back as None."""
    body = {"alexandria": {"provider": PROVIDER, "capability": CAPABILITY, "options": {
        "keywords": phrases, "location_code": LOCATION_CODE, "language_code": LANGUAGE,
    }}}
    try:
        reply = httpx.post(ALEXANDRIA_URL, json=body, headers={"Authorization": f"Bearer {api_key}"}, timeout=120)
    except httpx.HTTPError as error:
        raise VolumeError(f"Couldn't reach Firecrawl: {error}") from error
    if reply.status_code == 401:
        raise VolumeError("Firecrawl turned down the API key. Check it in Settings.")
    if reply.status_code == 402:
        raise VolumeError(f"Firecrawl is out of credits. Add credits at {FIRECRAWL_BILLING} and try again.")
    if reply.status_code == 429:
        raise VolumeError("Firecrawl is busy. Wait a minute and try again.")
    try:
        data = reply.json()
    except ValueError as error:
        raise VolumeError(f"Firecrawl sent back something that isn't JSON (status {reply.status_code}).") from error
    if reply.status_code >= 400 or data.get("success") is False:
        raise VolumeError(f"Firecrawl couldn't run the lookup: {str(data.get('error') or reply.status_code)[:300]}")
    results = (data.get("data") or {}).get("alexandria") or []
    if not results:
        raise VolumeError("Firecrawl sent back no result for the lookup.")
    problem = error_of(results[0]) if isinstance(results[0], dict) else ""
    if problem:
        raise VolumeError(f"DataForSEO couldn't count the searches: {problem[:300]}")
    found: dict[str, Optional[int]] = {phrase: None for phrase in phrases}
    for record in records_in(results[0]):
        phrase = clean(record.get("keyword"))
        if phrase in found:
            volume = record.get("search_volume")
            found[phrase] = int(volume) if isinstance(volume, (int, float)) and not isinstance(volume, bool) else None
    return found, credits_in(data) or CREDITS_PER_CALL


# What a press would do


def wanted(request: Request, session: Session) -> list[str]:
    """Every phrase the ranked topics use, then the keywords you track."""
    from .routes_seo import chosen  # routes_seo loads volumes from here

    found: list[str] = []
    for topic in chosen(request, session, None, None):
        for row in topic["breakdown"]["phrases"]:
            if row["phrase"] not in found:
                found.append(row["phrase"])
    for keyword in session.exec(select(SeoKeyword.keyword)).all():
        phrase = clean(keyword)
        if countable(phrase) and phrase not in found:
            found.append(phrase)
    return found


def stale(session: Session, phrases: list[str]) -> list[str]:
    """The phrases never looked up, or looked up more than FRESH_DAYS ago."""
    since = utcnow() - timedelta(days=FRESH_DAYS)
    fresh = {
        row.phrase for row in session.exec(select(SeoVolume).where(SeoVolume.phrase.in_(phrases))).all()  # type: ignore[attr-defined]
        if row.fetched_at.replace(tzinfo=since.tzinfo) >= since
    } if phrases else set()
    return [phrase for phrase in phrases if phrase not in fresh]


def unnamed(session: Session) -> list[ContentQuestion]:
    named = set(session.exec(select(SeoQuestionPhrase.question_id)).all())
    return [question for question in active_questions(session) if question.id not in named]


def plan(request: Request, session: Session) -> dict[str, Any]:
    phrases = wanted(request, session)
    todo = stale(session, phrases)
    calls = -(-len(todo) // BATCH)
    credits = calls * CREDITS_PER_CALL
    api = usage.BY_ID["firecrawl"]
    price = usage.unit_price(api, usage.saved_prices(session))
    last = session.exec(select(func.max(SeoVolume.fetched_at))).one()
    looked = [phrase for phrase in phrases if phrase not in todo]
    missing = unnamed(session)
    return {
        "phrases": len(phrases),
        "looked_up": len(looked),
        "to_look_up": len(todo),
        "calls": calls,
        "credits": credits,
        "cost": round(credits * price, 4) if price is not None else None,
        "has_key": bool(settings_module.read(session).firecrawl_api_key.get_secret_value()),
        "location": LOCATION,
        "fresh_days": FRESH_DAYS,
        "last_looked_up": last.isoformat() if last else None,
        "questions": len(active_questions(session)),
        "questions_without_phrases": len(missing),
        "phrase_prompts": min(MAX_PROMPTS, -(-len(missing) // QUESTIONS_PER_PROMPT)),
        "billing_url": FIRECRAWL_BILLING,
    }


@router.get("/volumes")
def volume_plan(request: Request, session: Session = Depends(get_session)) -> dict:
    return plan(request, session)


@router.post("/volumes")
def look_up_volumes(request: Request, session: Session = Depends(get_session)) -> dict:
    """Look up every phrase not looked up in the last FRESH_DAYS. Costs CREDITS_PER_CALL Firecrawl credits per BATCH."""
    key = settings_module.read(session).firecrawl_api_key.get_secret_value()
    if not key:
        raise HTTPException(422, "Add a Firecrawl API key in Settings first: the search volumes are paid with its credits.")
    todo = stale(session, wanted(request, session))
    if not todo:
        return {**plan(request, session), "looked_up_now": 0, "with_numbers": 0}
    done = with_numbers = 0
    for start in range(0, len(todo), BATCH):
        batch = todo[start : start + BATCH]
        try:
            found, credits = lookup(key, batch)
        except VolumeError as error:
            if done:  # what came back before stays saved
                session.commit()
            raise HTTPException(502, str(error)) from error
        usage.record("firecrawl", credits)
        existing = {row.phrase: row for row in session.exec(select(SeoVolume).where(SeoVolume.phrase.in_(batch))).all()}  # type: ignore[attr-defined]
        for phrase, searches in found.items():
            row = existing.get(phrase) or SeoVolume(phrase=phrase)
            row.searches, row.location, row.fetched_at = searches, LOCATION, utcnow()
            session.add(row)
            done += 1
            with_numbers += searches is not None and searches > 0
        session.commit()
    return {**plan(request, session), "looked_up_now": done, "with_numbers": with_numbers}


# Naming phrases


class PhrasesRequest(BaseModel):
    redo: bool = False  # name phrases again for questions that have them


@router.post("/phrases")
def name_phrases(body: PhrasesRequest, request: Request, session: Session = Depends(get_session)) -> dict:
    """Name search phrases for up to MAX_PROMPTS × QUESTIONS_PER_PROMPT questions without any: one AI call each batch."""
    from .seo_writer import ask  # seo_writer's error handling for AI calls

    questions = active_questions(session) if body.redo else unnamed(session)
    questions = questions[: MAX_PROMPTS * QUESTIONS_PER_PROMPT]
    named = added = 0
    for start in range(0, len(questions), QUESTIONS_PER_PROMPT):
        batch = questions[start : start + QUESTIONS_PER_PROMPT]
        listing = "\n".join(f"{number}. {question.question}" for number, question in enumerate(batch, start=1))
        try:
            reply = ask(request, session, PHRASES_PROMPT.format(most=PHRASES_PER_QUESTION, questions=listing))
        except HTTPException:
            if named:
                break  # keep what earlier batches named; the button names the rest next time
            raise
        given = reply.get("phrases") if isinstance(reply.get("phrases"), dict) else {}
        for number, question in enumerate(batch, start=1):
            rows = given.get(str(number))
            phrases = []
            for phrase in rows if isinstance(rows, list) else []:
                phrase = clean(text_of(phrase, 120))
                if countable(phrase) and len(phrase.split()) >= 2 and phrase not in phrases:
                    phrases.append(phrase)
            if not phrases:
                continue
            if body.redo:
                for old in session.exec(select(SeoQuestionPhrase).where(SeoQuestionPhrase.question_id == question.id)).all():
                    session.delete(old)
                session.flush()  # deletes first, so a phrase named again doesn't clash with its old row
            for phrase in phrases[:PHRASES_PER_QUESTION]:
                session.add(SeoQuestionPhrase(question_id=question.id, phrase=phrase))  # type: ignore[arg-type]
                added += 1
            named += 1
        session.commit()
    if questions and not named:
        raise HTTPException(502, "The model sent back no search phrases. Try again.")
    return {"named": named, "phrases": added, "left": len(unnamed(session)), "plan": plan(request, session)}
