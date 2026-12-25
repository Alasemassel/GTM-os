"""The SEO hub: one place to see how the site does on Google and to plan what to publish next.

- Dashboard: where SEO stands at a glance: plain verdicts, page-one counts, positions, clusters and the content pipeline.

- Overview: brand and non-brand searches from the last Search Console pull, what changed since the pull before, the
  daily trend, and quick wins (searches close to page 1, and pages Google shows often but few people click).
- Clusters: the target keyword each pillar page and its posts aim at. Each one is matched, by words, against Google's
  searches and the forum questions (priorities.py), so it shows its demand and where the site ranks.
- Calendar: posts from idea to published. A published post with a live URL shows its own clicks and position.
"""

import json
import re
from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel, Field as PydanticField
from sqlmodel import Session, select

from .db import get_session
from .models import ContentQuestion, Draft, SearchConsoleDay, SearchConsolePull, SearchTerm, SearchTermSnapshot, SeoCluster, SeoKeyword, SeoPost, SeoTitleIdea, SeoVolume, utcnow
from .priorities import FORUM_SEARCHES, REACHABLE, TOP, ctr_at, demand_of, is_brand, matches, target_for, words, worth_writing
from .routes_seo import current_site, last_completed, terms_for

router = APIRouter(prefix="/api/seo")

Status = Literal["idea", "planned", "drafting", "review", "published"]
STATUSES = ("idea", "planned", "drafting", "review", "published")
CLOSE_FROM, CLOSE_TO = 4.0, 20.0  # "striking distance": on page 1 or 2, but under the top 3
LOW_CTR = 0.02  # a search seen this often on page 1 should earn more clicks than this
LOW_CTR_IMPRESSIONS = 100
MIN_IMPRESSIONS = 3  # fewer is noise: one person's typo
MOVED = 1.0  # positions a search must move to count as a change
SHOWN = 8


# Numbers


def summary(terms: list[Any]) -> dict[str, Any]:
    impressions, clicks = sum(term.impressions for term in terms), sum(term.clicks for term in terms)
    position = round(sum(term.position * term.impressions for term in terms) / impressions, 1) if impressions else None
    return {
        "searches": len(terms), "impressions": impressions, "clicks": clicks, "position": position,
        "ctr": round(clicks / impressions, 4) if impressions else None,
    }


def term_view(term: Any, before: Optional[Any] = None) -> dict[str, Any]:
    return {
        "query": term.query, "clicks": term.clicks, "impressions": term.impressions, "position": term.position, "page": term.page,
        "ctr": round(term.clicks / term.impressions, 4) if term.impressions else None,
        "previous_position": before.position if before is not None else None,
    }


def completed_pulls(session: Session, site: str) -> list[SearchConsolePull]:
    """The finished pulls from `site`, newest first: pulls from another property are never compared with its own."""
    if not site:
        return []
    return list(session.exec(
        select(SearchConsolePull).where(SearchConsolePull.status == "completed", SearchConsolePull.site == site)
        .order_by(SearchConsolePull.id.desc())  # type: ignore[union-attr]
    ).all())


def ensure_snapshot(session: Session, pull: SearchConsolePull) -> None:
    """Pulls made before snapshots were kept still have their searches in SearchTerm: keep them as that pull's snapshot."""
    if session.exec(select(SearchTermSnapshot).where(SearchTermSnapshot.pull_id == pull.id)).first() is not None:
        return
    for term in session.exec(select(SearchTerm).where(SearchTerm.pull_id == pull.id)).all():
        session.add(SearchTermSnapshot(
            pull_id=pull.id, query=term.query, clicks=term.clicks, impressions=term.impressions, position=term.position, page=term.page,
        ))
    session.commit()


def snapshot(session: Session, pull: Optional[SearchConsolePull]) -> list[SearchTermSnapshot]:
    if pull is None:
        return []
    return list(session.exec(select(SearchTermSnapshot).where(SearchTermSnapshot.pull_id == pull.id)).all())


def overview(session: Session, site: str) -> dict[str, Any]:
    """The hub for the property set now (`site`); after a switch, the other property's numbers are not shown under it."""
    pulls = completed_pulls(session, site)
    latest, previous = (pulls[0] if pulls else None), (pulls[1] if len(pulls) > 1 else None)
    if latest is not None:
        ensure_snapshot(session, latest)
    terms = snapshot(session, latest)
    before = {term.query: term for term in snapshot(session, previous)}
    brand = [term for term in terms if is_brand(term.query)]
    other = [term for term in terms if not is_brand(term.query)]
    earlier_brand = [term for term in before.values() if is_brand(term.query)]
    earlier_other = [term for term in before.values() if not is_brand(term.query)]
    moved = []
    for term in terms:
        old = before.get(term.query)
        if old is not None and abs(old.position - term.position) >= MOVED:
            moved.append((old.position - term.position, term, old))  # positive: climbed
    moved.sort(key=lambda item: (-abs(item[0]), -item[1].impressions))
    new = [term for term in terms if previous is not None and term.query not in before and not is_brand(term.query) and term.impressions >= MIN_IMPRESSIONS]
    close = sorted(
        (term for term in other if CLOSE_FROM <= term.position <= CLOSE_TO and term.impressions >= MIN_IMPRESSIONS and worth_writing(term.query)),
        key=lambda term: -term.impressions,
    )
    unclicked = sorted(
        (term for term in terms if term.position <= 10 and term.impressions >= LOW_CTR_IMPRESSIONS and term.clicks / term.impressions < LOW_CTR),
        key=lambda term: -term.impressions,
    )
    last = last_completed(session)  # the daily totals are replaced by each pull, so they are the last pull's property's
    days = list(session.exec(select(SearchConsoleDay).order_by(SearchConsoleDay.day)).all()) if last is not None and site and last.site == site else []  # type: ignore[arg-type]
    return {
        "pull": {"id": latest.id, "start_date": latest.start_date, "end_date": latest.end_date, "finished_at": latest.finished_at.isoformat() if latest.finished_at else None} if latest else None,
        "previous_pull": {"id": previous.id, "start_date": previous.start_date, "end_date": previous.end_date} if previous else None,
        "brand": {**summary(brand), "previous": summary(earlier_brand) if previous else None, "top": [term_view(term, before.get(term.query)) for term in sorted(brand, key=lambda t: -t.impressions)[:SHOWN]]},
        "non_brand": {**summary(other), "previous": summary(earlier_other) if previous else None},
        "climbed": [term_view(term, old) for change, term, old in moved if change > 0][:SHOWN],
        "dropped": [term_view(term, old) for change, term, old in moved if change < 0][:SHOWN],
        "new": [term_view(term) for term in sorted(new, key=lambda t: -t.impressions)][:SHOWN],
        "close_to_page_one": [term_view(term, before.get(term.query)) for term in close][:SHOWN],
        "unclicked": [term_view(term, before.get(term.query)) for term in unclicked][:SHOWN],
        "days": [{"day": day.day, "clicks": day.clicks, "impressions": day.impressions, "position": day.position} for day in days],
    }


@router.get("/overview")
def get_overview(request: Request, session: Session = Depends(get_session)) -> dict:
    return overview(session, current_site(request, session))


# Dashboard

BUCKETS = ((1.0, 3.0, "Top 3"), (3.0, 10.0, "4 to 10"), (10.0, 20.0, "11 to 20"), (20.0, 50.0, "21 to 50"), (50.0, float("inf"), "Past 50"))
STALE_DAYS = 7  # a read older than this no longer says where the site stands


def buckets(terms: list[Any]) -> list[dict[str, Any]]:
    """Non-brand searches by where the site ranks for them: how many sit on page one, how many are close."""
    rows = []
    for low, high, label in BUCKETS:
        inside = [term for term in terms if (term.position >= low if low == 1.0 else term.position > low) and term.position <= high]
        rows.append({"label": label, "searches": len(inside), "impressions": sum(term.impressions for term in inside)})
    return rows


def signal(level: str, title: str, detail: str) -> dict[str, str]:
    return {"level": level, "title": title, "detail": detail}


def signals(latest: Optional[SearchConsolePull], brand: dict[str, Any], other: dict[str, Any], page_one: int, close: int,
            clusters: list[dict[str, Any]], posts: list[SeoPost], overdue: list[SeoPost],
            tracked: Optional[list[dict[str, Any]]] = None) -> list[dict[str, str]]:
    """Where SEO stands, one plain verdict per area, worst first: good, warn or bad."""
    found: list[dict[str, str]] = []
    if latest is None:
        return [signal("bad", "No Google data yet", "Connect Search Console in the SEO hub and read it: everything here comes from it.")]
    finished = latest.finished_at or latest.started_at
    finished = finished if finished.tzinfo else finished.replace(tzinfo=utcnow().tzinfo)
    age = (utcnow() - finished).days
    if age > STALE_DAYS:
        found.append(signal("warn", "The Google data is old", f"Last read {age} days ago. Press Refresh in the SEO hub."))
    position = brand["position"]
    if position is None:
        found.append(signal("warn", "Nobody searched for your name", "No brand searches in the last 90 days."))
    elif position <= 1.5:
        found.append(signal("good", "First for your own name", f"Searches for Wasat find you at position {position:.1f}."))
    else:
        found.append(signal("bad" if position > 3 else "warn", "Not first for your own name",
                            f"Searches for Wasat find you around position {position:.1f}, so people looking for you can land elsewhere. "
                            "Fix the homepage title, add Organization markup, and use one description everywhere."))
    total = brand["impressions"] + other["impressions"]
    share = other["impressions"] / total if total else 0.0
    if share < 0.1:
        found.append(signal("bad", "Almost nobody finds you without your name",
                            f"Only {share:.0%} of your Google impressions come from searches that don't name Wasat. Content is how that grows."))
    elif share < 0.3:
        found.append(signal("warn", "Few people find you without your name", f"{share:.0%} of your Google impressions don't name Wasat."))
    else:
        found.append(signal("good", "People find you without your name", f"{share:.0%} of your Google impressions don't name Wasat."))
    if page_one:
        found.append(signal("good", f"On page one for {page_one} {'search' if page_one == 1 else 'searches'}", "Besides your name, in the top 10."))
    else:
        found.append(signal("bad", "Not on page one for anything but your name", "No search besides Wasat puts you in Google's top 10 yet."))
    if close:
        found.append(signal("warn", f"{close} {'search is' if close == 1 else 'searches are'} close to page one",
                            "Ranked 4th to 20th: the quickest wins. See them in the SEO hub's Overview."))
    ranking = sum(1 for cluster in clusters if cluster["state"] != "not ranking")
    if clusters:
        level = "good" if ranking * 2 >= len(clusters) else ("warn" if ranking else "bad")
        found.append(signal(level, f"{ranking} of {len(clusters)} keyword clusters rank", "A cluster ranks when Google shows you within the top 30 for its searches."))
    if tracked:
        on_page_one = sum(1 for keyword in tracked if keyword["position"] is not None and keyword["position"] <= 10)
        level = "good" if on_page_one * 2 >= len(tracked) else ("warn" if on_page_one else "bad")
        found.append(signal(level, f"On page one for {on_page_one} of the {len(tracked)} {'keyword' if len(tracked) == 1 else 'keywords'} you track",
                            "See each one under Keywords, with ideas to climb."))
    published = sum(1 for post in posts if post.status == "published")
    if not published:
        found.append(signal("warn", "Nothing published yet", "Posts in the content calendar count once they're published with their live URL."))
    if overdue:
        found.append(signal("warn", f"{len(overdue)} {'post is' if len(overdue) == 1 else 'posts are'} past due", "In the content calendar, due before today and not published."))
    order = {"bad": 0, "warn": 1, "good": 2}
    return sorted(found, key=lambda item: order[item["level"]])


def dashboard(session: Session, site: str, today: Optional[date] = None) -> dict[str, Any]:
    """Where SEO stands for the property set now (`site`): another property's pulls are neither shown nor compared."""
    today = today or utcnow().date()
    pulls = completed_pulls(session, site)
    latest, previous = (pulls[0] if pulls else None), (pulls[1] if len(pulls) > 1 else None)
    if latest is not None:
        ensure_snapshot(session, latest)
    terms, earlier = snapshot(session, latest), snapshot(session, previous)
    other = [term for term in terms if not is_brand(term.query)]
    other_before = [term for term in earlier if not is_brand(term.query)]
    brand = summary([term for term in terms if is_brand(term.query)])
    numbers = summary(other)
    page_one = sum(1 for term in other if term.position <= 10 and term.impressions >= MIN_IMPRESSIONS)
    close = sum(1 for term in other if CLOSE_FROM <= term.position <= CLOSE_TO and term.impressions >= MIN_IMPRESSIONS)
    clusters = every_cluster(session, terms)
    posts = list(session.exec(select(SeoPost)).all())
    overdue = sorted((post for post in posts if post.status != "published" and post.due and post.due < today.isoformat()), key=lambda post: post.due)
    upcoming = sorted((post for post in posts if post.status != "published" and post.due and post.due >= today.isoformat()), key=lambda post: post.due)
    month = today.isoformat()[:7]
    before = {term.query: term for term in earlier}
    ranked = keywords(session, terms, before)
    return {
        "pull": {"start_date": latest.start_date, "end_date": latest.end_date, "finished_at": latest.finished_at.isoformat() if latest.finished_at else None} if latest else None,
        "compared_with": {"start_date": previous.start_date, "end_date": previous.end_date} if previous else None,
        "signals": signals(latest, brand, numbers, page_one, close, clusters, posts, overdue, ranked["tracked"]),
        "keywords": ranked,
        "brand": {**brand, "previous": summary([term for term in earlier if is_brand(term.query)]) if previous else None},
        "non_brand": {**numbers, "previous": summary(other_before) if previous else None, "page_one": page_one, "close": close},
        "positions": buckets(other),
        "previous_positions": buckets(other_before) if previous else None,
        "clusters": {
            "total": len(clusters),
            "by_state": {state: sum(1 for cluster in clusters if cluster["state"] == state) for state in ("top 3", "ranking", "not ranking")},
            "rows": [{"id": c["id"], "name": c["name"], "keyword": c["keyword"], "state": c["state"], "position": c["google"]["position"],
                      "impressions": c["google"]["impressions"], "forum_seen": c["forum"]["seen"], "posts": sum(c["posts"].values())} for c in clusters],
        },
        "content": {
            "by_status": {status: sum(1 for post in posts if post.status == status) for status in STATUSES},
            "published_this_month": sum(1 for post in posts if post.published_at and post.published_at.isoformat()[:7] == month),
            "overdue": [{"id": post.id, "title": post.title, "due": post.due, "status": post.status} for post in overdue][:SHOWN],
            "upcoming": [{"id": post.id, "title": post.title, "due": post.due, "status": post.status} for post in upcoming][:SHOWN],
        },
    }


@router.get("/dashboard")
def get_dashboard(request: Request, session: Session = Depends(get_session)) -> dict:
    return dashboard(session, current_site(request, session))


# Keywords to rank for

FOUND_SHOWN = 15  # searches Google already shows the site for, besides the ones you track
RELATED_SHOWN = 5
QUESTIONS_SHOWN = 3
FEW_CLICKS_IMPRESSIONS = 50


def normal(keyword: str) -> str:
    return re.sub(r"\s+", " ", keyword.strip().lower())


def page_of(url: str) -> str:
    path = re.sub(r"^https?://[^/]+", "", url or "")
    return "your homepage" if path in ("", "/") else path


def idea(kind: str, text: str, title: str = "") -> dict[str, str]:
    """One thing to do to rank higher. A title means it can become a post in the content calendar."""
    return {"kind": kind, "text": text, "title": title}


def ideas_for(keyword: str, position: Optional[float], numbers: dict[str, Any], page: str, near: list[Any],
              questions: list[ContentQuestion], posts: list[SeoPost]) -> list[dict[str, str]]:
    """Plain, rule-based ideas from what Google and the forums show: no AI call, so it costs nothing to refresh."""
    found: list[dict[str, str]] = []
    open_posts = [post for post in posts if post.status != "published"]
    if open_posts:
        post = open_posts[0]
        found.append(idea("finish", f"You already have \u201c{post.title}\u201d in the calendar ({post.status}). Finishing and publishing it is the next step."))
    if position is None or position > REACHABLE:
        where = "Google hasn\u2019t shown you for it in the last 90 days." if position is None else f"You\u2019re around position {position:.0f}, where almost nobody looks."
        found.append(idea("write", f"{where} Write one page aimed at \u201c{keyword}\u201d: put it in the title, the URL and the first paragraph, and answer it in the first few lines.",
                          title="" if open_posts else keyword[:1].upper() + keyword[1:]))
    elif position > 10:
        found.append(idea("expand", f"You\u2019re on page {2 if position <= 20 else 3} with {page}. Make it the most complete answer: add a section for each related search below, a short FAQ, and a clear summary at the top."))
        found.append(idea("link", f"Link to {page} from your other posts and your homepage, using \u201c{keyword}\u201d or close words as the link text."))
    elif position > TOP:
        found.append(idea("improve", f"You\u2019re on page one with {page} but under the top 3. Put \u201c{keyword}\u201d at the start of the title tag, add an FAQ that answers the questions below, and refresh the date with real updates."))
    else:
        found.append(idea("keep", f"You\u2019re in the top 3 with {page}. Keep it fresh: update it every few months and add new questions as people ask them."))
    impressions, ctr = numbers["impressions"], numbers["ctr"]
    if position is not None and position <= 10 and impressions >= FEW_CLICKS_IMPRESSIONS and ctr is not None and ctr < LOW_CTR:
        found.append(idea("snippet", f"Google showed you {impressions:,} times but few clicked. Rewrite the page\u2019s title and meta description so the snippet answers the search."))
    for question in questions:
        asked = f"asked {question.seen} times on forums" if question.seen > 1 else "asked on a forum"
        found.append(idea("answer", f"Answer \u201c{question.question}\u201d ({asked}): as its own post, or as a section of the page.", title=question.question))
    for term in near:
        if term.query != keyword and (position is None or term.position > TOP):
            found.append(idea("section", f"Cover \u201c{term.query}\u201d too: Google shows you for it at {term.position:.0f}, {term.impressions:,} times.", title=term.query[:1].upper() + term.query[1:]))
            break
    return found


def title_view(idea: SeoTitleIdea) -> dict[str, Any]:
    try:
        answers = [str(one) for one in json.loads(idea.answers)]
    except ValueError:
        answers = []
    return {"id": idea.id, "keyword": idea.keyword, "title": idea.title, "angle": idea.angle, "kind": idea.kind, "answers": answers, "post_id": idea.post_id}


def keyword_view(keyword: str, terms: list[Any], before: dict[str, Any], questions: list[ContentQuestion], posts: list[SeoPost],
                 tracked: Optional[SeoKeyword] = None, titles: Optional[list[SeoTitleIdea]] = None, shown: int = QUESTIONS_SHOWN,
                 searches: Optional[dict[str, Optional[int]]] = None) -> dict[str, Any]:
    wanted = words(keyword)
    exact = next((term for term in terms if normal(term.query) == keyword), None)
    near = sorted((term for term in terms if not is_brand(term.query) and related([wanted], term.query)), key=lambda term: -term.impressions)
    mine = [exact] if exact is not None else near
    numbers = summary(mine)
    position = exact.position if exact is not None else numbers["position"]
    if exact is not None:
        old = before.get(exact.query)
        previous = old.position if old is not None else None
    else:
        previous = summary([before[term.query] for term in near if term.query in before])["position"]
    page = (exact or (near[0] if near else None))
    asked = sorted((question for question in questions if related([wanted], question.question)), key=lambda question: -question.seen)[:shown]
    planned = [post for post in posts if normal(post.keyword) == keyword or related([wanted], post.keyword or post.title)]
    return {
        "id": tracked.id if tracked else None,
        "keyword": keyword,
        "tracked": tracked is not None,
        "match": "exact" if exact is not None else ("related" if near else None),
        "position": round(position, 1) if position is not None else None,
        "previous_position": round(previous, 1) if previous is not None else None,
        "impressions": numbers["impressions"], "clicks": numbers["clicks"], "ctr": numbers["ctr"],
        "page": page.page if page is not None else "",
        "state": "not ranking" if position is None or position > REACHABLE else ("top 3" if position <= TOP else ("page one" if position <= 10 else "close")),
        "related": [term_view(term, before.get(term.query)) for term in near if term is not exact][:RELATED_SHOWN],
        "questions": [{"id": q.id, "question": q.question, "url": q.url, "seen": q.seen} for q in asked],
        "posts": [{"id": post.id, "title": post.title, "status": post.status} for post in planned],
        "ideas": ideas_for(keyword, position, numbers, page_of(page.page) if page is not None else "the page", near[:RELATED_SHOWN], asked[:QUESTIONS_SHOWN], planned),
        "titles": [title_view(idea) for idea in titles or []],
        "monthly_searches": (searches or {}).get(keyword),  # from the keyword tool; None until looked up, or no number
        "looked_up": keyword in (searches or {}),
    }


def latest_terms(session: Session, site: str) -> tuple[list[SearchTermSnapshot], dict[str, SearchTermSnapshot]]:
    """The searches from the last Search Console read of `site`, and the read before it by query."""
    pulls = completed_pulls(session, site)
    latest, previous = (pulls[0] if pulls else None), (pulls[1] if len(pulls) > 1 else None)
    if latest is not None:
        ensure_snapshot(session, latest)
    return snapshot(session, latest), {term.query: term for term in snapshot(session, previous)}


def one_keyword(session: Session, site: str, keyword: str, shown: int = QUESTIONS_SHOWN) -> dict[str, Any]:
    """Everything known about one keyword on `site`: where it ranks, the searches around it and the questions people ask."""
    terms, before = latest_terms(session, site)
    questions = list(session.exec(select(ContentQuestion).where(ContentQuestion.status.in_(("new", "saved", "used")))).all())  # type: ignore[attr-defined]
    posts = list(session.exec(select(SeoPost)).all())
    tracked = session.exec(select(SeoKeyword).where(SeoKeyword.keyword == keyword)).first()
    titles = list(session.exec(select(SeoTitleIdea).where(SeoTitleIdea.keyword == keyword).order_by(SeoTitleIdea.id)).all())  # type: ignore[arg-type]
    volume = session.exec(select(SeoVolume).where(SeoVolume.phrase == keyword)).first()
    return keyword_view(keyword, terms, before, questions, posts, tracked, titles, shown, {keyword: volume.searches} if volume else {})


def keywords(session: Session, terms: list[Any], before: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The keywords you track, then the searches Google already shows the site for that you don't track yet."""
    questions = list(session.exec(select(ContentQuestion).where(ContentQuestion.status.in_(("new", "saved", "used")))).all())  # type: ignore[attr-defined]
    posts = list(session.exec(select(SeoPost)).all())
    targets = list(session.exec(select(SeoKeyword).order_by(SeoKeyword.created_at)).all())  # type: ignore[arg-type]
    taken = {target.keyword for target in targets}
    titles: dict[str, list[SeoTitleIdea]] = {}
    for idea in session.exec(select(SeoTitleIdea).order_by(SeoTitleIdea.id)).all():  # type: ignore[arg-type]
        titles.setdefault(idea.keyword, []).append(idea)
    found = sorted(
        (term for term in terms if worth_writing(term.query) and term.impressions >= MIN_IMPRESSIONS and normal(term.query) not in taken),
        key=lambda term: (-term.impressions, term.position),
    )[:FOUND_SHOWN]
    searches = {row.phrase: row.searches for row in session.exec(select(SeoVolume)).all()}
    return {
        "tracked": [keyword_view(target.keyword, terms, before, questions, posts, target, titles.get(target.keyword), searches=searches) for target in targets],
        "found": [keyword_view(normal(term.query), terms, before, questions, posts, None, titles.get(normal(term.query)), searches=searches) for term in found],
    }


class KeywordIn(BaseModel):
    keyword: str = PydanticField(min_length=1, max_length=120)


@router.post("/keywords", status_code=201)
def add_keyword(body: KeywordIn, session: Session = Depends(get_session)) -> dict:
    keyword = normal(body.keyword)
    if not keyword:
        raise HTTPException(422, "Type a keyword.")
    target = SeoKeyword(keyword=keyword)
    session.add(target)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, f"You already track \u201c{keyword}\u201d.")
    session.refresh(target)
    return {"id": target.id, "keyword": target.keyword}


@router.delete("/keywords/{keyword_id}", status_code=204)
def delete_keyword(keyword_id: int, session: Session = Depends(get_session)) -> Response:
    target = session.get(SeoKeyword, keyword_id)
    if target is None:
        raise HTTPException(404, "That keyword isn\u2019t tracked.")
    session.delete(target)
    session.commit()
    return Response(status_code=204)


# Clusters


def keywords_of(cluster: SeoCluster) -> list[str]:
    extra = [line.strip() for line in cluster.keywords.replace(",", "\n").splitlines()]
    return [keyword for keyword in [cluster.keyword.strip(), *extra] if keyword]


def related(keyword_words: list[frozenset[str]], text: str) -> bool:
    said = words(text)
    return any(matches(wanted, said) or (said and matches(said, wanted)) for wanted in keyword_words)


def cluster_view(cluster: SeoCluster, terms: list[SearchTerm], questions: list[ContentQuestion], posts: list[SeoPost]) -> dict[str, Any]:
    wanted = [words(keyword) for keyword in keywords_of(cluster)]
    found = [term for term in terms if not is_brand(term.query) and related(wanted, term.query)]
    asked = [question for question in questions if related(wanted, question.question)]
    mine = [post for post in posts if post.cluster_id == cluster.id]
    numbers = summary(found)
    position = numbers["position"]
    return {
        "id": cluster.id, "name": cluster.name, "keyword": cluster.keyword, "keywords": cluster.keywords, "notes": cluster.notes,
        "priority": cluster.priority,
        "google": numbers,
        "state": "not ranking" if position is None or position > REACHABLE else ("top 3" if position <= TOP else "ranking"),
        "searches": [term_view(term) for term in sorted(found, key=lambda t: -t.impressions)[:SHOWN]],
        "forum": {"questions": len(asked), "seen": sum(question.seen for question in asked)},
        "questions": [{"id": q.id, "question": q.question, "url": q.url, "seen": q.seen} for q in sorted(asked, key=lambda q: -q.seen)[:SHOWN]],
        "posts": {status: sum(1 for post in mine if post.status == status) for status in STATUSES},
    }


def every_cluster(session: Session, terms: list[Any]) -> list[dict[str, Any]]:  # searches or snapshots of them: same fields
    clusters = list(session.exec(select(SeoCluster)).all())
    questions = list(session.exec(select(ContentQuestion).where(ContentQuestion.status.in_(("new", "saved", "used")))).all())  # type: ignore[attr-defined]
    posts = list(session.exec(select(SeoPost)).all())
    views = [cluster_view(cluster, terms, questions, posts) for cluster in clusters]
    views.sort(key=lambda view: (view["priority"], -max(view["google"]["impressions"], FORUM_SEARCHES * view["forum"]["seen"]), view["name"]))
    return views


class ClusterIn(BaseModel):
    name: str = PydanticField(min_length=1, max_length=120)
    keyword: str = PydanticField(min_length=1, max_length=120)
    keywords: str = PydanticField(default="", max_length=2000)
    notes: str = PydanticField(default="", max_length=4000)
    priority: int = PydanticField(default=2, ge=1, le=3)


class ClusterEdit(BaseModel):
    name: Optional[str] = PydanticField(default=None, min_length=1, max_length=120)
    keyword: Optional[str] = PydanticField(default=None, min_length=1, max_length=120)
    keywords: Optional[str] = PydanticField(default=None, max_length=2000)
    notes: Optional[str] = PydanticField(default=None, max_length=4000)
    priority: Optional[int] = PydanticField(default=None, ge=1, le=3)


@router.get("/clusters")
def list_clusters(request: Request, session: Session = Depends(get_session)) -> list[dict]:
    return every_cluster(session, terms_for(request, session))


@router.post("/clusters", status_code=201)
def add_cluster(request: Request, body: ClusterIn, session: Session = Depends(get_session)) -> dict:
    cluster = SeoCluster(**{key: value.strip() if isinstance(value, str) else value for key, value in body.model_dump().items()})
    session.add(cluster)
    session.commit()
    return next(view for view in every_cluster(session, terms_for(request, session)) if view["id"] == cluster.id)


@router.patch("/clusters/{cluster_id}")
def edit_cluster(request: Request, cluster_id: int, body: ClusterEdit, session: Session = Depends(get_session)) -> dict:
    cluster = session.get(SeoCluster, cluster_id)
    if cluster is None:
        raise HTTPException(404, "That cluster no longer exists.")
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(cluster, key, value.strip() if isinstance(value, str) else value)
    session.add(cluster)
    session.commit()
    return next(view for view in every_cluster(session, terms_for(request, session)) if view["id"] == cluster.id)


@router.delete("/clusters/{cluster_id}", status_code=204)
def delete_cluster(cluster_id: int, session: Session = Depends(get_session)) -> Response:
    cluster = session.get(SeoCluster, cluster_id)
    if cluster is not None:
        for post in session.exec(select(SeoPost).where(SeoPost.cluster_id == cluster_id)).all():
            post.cluster_id = None  # its posts stay on the calendar
            session.add(post)
        session.delete(cluster)
        session.commit()
    return Response(status_code=204)


# Posts


def same_page(first: str, second: str) -> bool:
    def bare(url: str) -> str:
        return url.strip().lower().split("#")[0].split("?")[0].removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")

    return bool(first.strip()) and bare(first) == bare(second)


def post_view(post: SeoPost, terms: list[SearchTerm], body: bool = False) -> dict[str, Any]:
    on_page = [term for term in terms if post.url and same_page(term.page, post.url)]
    wanted = [words(post.keyword)] if post.keyword.strip() else []
    for_keyword = [term for term in terms if wanted and not is_brand(term.query) and related(wanted, term.query)]
    view: dict[str, Any] = {
        "id": post.id, "cluster_id": post.cluster_id, "title": post.title, "keyword": post.keyword, "slug": post.slug, "status": post.status,
        "due": post.due, "url": post.url, "meta_title": post.meta_title, "meta_description": post.meta_description, "notes": post.notes,
        "draft_id": post.draft_id, "words": len(post.body.split()),
        "created_at": post.created_at.isoformat(), "updated_at": post.updated_at.isoformat(),
        "published_at": post.published_at.isoformat() if post.published_at else None,
        "page": {**summary(on_page), "searches": [term_view(term) for term in sorted(on_page, key=lambda t: -t.impressions)[:SHOWN]]},
        "keyword_rank": summary(for_keyword),
    }
    if body:
        view["body"] = post.body
    return view


class PostIn(BaseModel):
    title: str = PydanticField(min_length=1, max_length=200)
    keyword: str = PydanticField(default="", max_length=120)
    cluster_id: Optional[int] = None
    slug: str = PydanticField(default="", max_length=200)
    status: Status = "idea"
    due: str = PydanticField(default="", max_length=10)
    url: str = PydanticField(default="", max_length=500)
    meta_title: str = PydanticField(default="", max_length=200)
    meta_description: str = PydanticField(default="", max_length=400)
    body: str = PydanticField(default="", max_length=200_000)
    notes: str = PydanticField(default="", max_length=4000)
    draft_id: Optional[int] = None


class PostEdit(BaseModel):
    title: Optional[str] = PydanticField(default=None, min_length=1, max_length=200)
    keyword: Optional[str] = PydanticField(default=None, max_length=120)
    cluster_id: Optional[int] = None
    clear_cluster: bool = False
    slug: Optional[str] = PydanticField(default=None, max_length=200)
    status: Optional[Status] = None
    due: Optional[str] = PydanticField(default=None, max_length=10)
    url: Optional[str] = PydanticField(default=None, max_length=500)
    meta_title: Optional[str] = PydanticField(default=None, max_length=200)
    meta_description: Optional[str] = PydanticField(default=None, max_length=400)
    body: Optional[str] = PydanticField(default=None, max_length=200_000)
    notes: Optional[str] = PydanticField(default=None, max_length=4000)


def checked(session: Session, cluster_id: Optional[int], due: Optional[str], url: Optional[str], draft_id: Optional[int] = None) -> None:
    if cluster_id is not None and session.get(SeoCluster, cluster_id) is None:
        raise HTTPException(422, "That cluster no longer exists.")
    if draft_id is not None and session.get(Draft, draft_id) is None:
        raise HTTPException(422, "That draft no longer exists.")
    if due:
        try:
            date.fromisoformat(due)
        except ValueError:
            raise HTTPException(422, "Give the due date as YYYY-MM-DD.") from None
    if url and not url.startswith(("http://", "https://")):
        raise HTTPException(422, "Give the live URL in full, starting with https://.")


@router.get("/posts")
def list_posts(request: Request, session: Session = Depends(get_session)) -> list[dict]:
    terms = terms_for(request, session)
    posts = list(session.exec(select(SeoPost)).all())
    posts.sort(key=lambda post: (post.status == "published", post.due or "9999", post.id or 0))
    return [post_view(post, terms) for post in posts]


@router.get("/posts/{post_id}")
def get_post(request: Request, post_id: int, session: Session = Depends(get_session)) -> dict:
    post = session.get(SeoPost, post_id)
    if post is None:
        raise HTTPException(404, "That post no longer exists.")
    return post_view(post, terms_for(request, session), body=True)


@router.post("/posts", status_code=201)
def add_post(request: Request, body: PostIn, session: Session = Depends(get_session)) -> dict:
    checked(session, body.cluster_id, body.due, body.url, body.draft_id)
    post = SeoPost(**body.model_dump())
    post.title = post.title.strip()
    if post.status == "published":
        post.published_at = utcnow()
    session.add(post)
    session.commit()
    session.refresh(post)
    return post_view(post, terms_for(request, session), body=True)


@router.patch("/posts/{post_id}")
def edit_post(request: Request, post_id: int, body: PostEdit, session: Session = Depends(get_session)) -> dict:
    post = session.get(SeoPost, post_id)
    if post is None:
        raise HTTPException(404, "That post no longer exists.")
    checked(session, body.cluster_id, body.due, body.url)
    changes = body.model_dump(exclude_none=True, exclude={"clear_cluster"})
    for key, value in changes.items():
        setattr(post, key, value.strip() if isinstance(value, str) and key != "body" else value)
    if body.clear_cluster:
        post.cluster_id = None
    if body.status == "published" and post.published_at is None:
        post.published_at = utcnow()
    elif body.status is not None and body.status != "published":
        post.published_at = None
    post.updated_at = utcnow()
    session.add(post)
    session.commit()
    session.refresh(post)
    return post_view(post, terms_for(request, session), body=True)


@router.delete("/posts/{post_id}", status_code=204)
def delete_post(post_id: int, session: Session = Depends(get_session)) -> Response:
    post = session.get(SeoPost, post_id)
    if post is not None:
        for idea in session.exec(select(SeoTitleIdea).where(SeoTitleIdea.post_id == post_id)).all():
            idea.post_id = None  # the title can be picked again
            session.add(idea)
        session.delete(post)
        session.commit()
    return Response(status_code=204)


# Blogs: each post with the goal behind it


GOAL_QUESTIONS = 5


def goal_of(post: SeoPost, terms: list[Any], questions: list[ContentQuestion], searches: dict[str, Optional[int]], answers: list[str]) -> dict[str, Any]:
    """What a blog is for, in numbers: the search it aims at, how many people make it, where the site ranks for it now,
    and the visitors a page in the top 3 would bring every 90 days (or first place, once it's in the top 3)."""
    keyword = normal(post.keyword)
    wanted = words(keyword) if keyword else frozenset()
    exact = next((term for term in terms if keyword and normal(term.query) == keyword), None)
    near = [term for term in terms if wanted and not is_brand(term.query) and related([wanted], term.query)]
    numbers = summary([exact] if exact is not None else near)
    position = exact.position if exact is not None else numbers["position"]
    asked = sorted((question for question in questions if wanted and related([wanted], question.question)), key=lambda question: -question.seen)
    by_text = {question.question: question for question in questions}
    chosen = [by_text[text] for text in answers if text in by_text] or asked
    monthly = searches.get(keyword) if keyword in searches else None
    demand, basis = demand_of(numbers["impressions"], sum(question.seen for question in asked), monthly if keyword in searches else None)
    target = target_for(position)
    return {
        "keyword": keyword,
        "monthly_searches": monthly,
        "looked_up": keyword in searches,
        "searches": demand,  # in 90 days
        "basis": basis if keyword else "none",
        "position": round(position, 1) if position is not None else None,
        "target": target,
        "visitors_now": round(demand * ctr_at(position)),
        "visitors_goal": round(demand * ctr_at(target)),
        "extra_visitors": round(demand * max(0.0, ctr_at(target) - ctr_at(position))),
        "reached": position is not None and position <= TOP,
        "questions": [{"id": q.id, "question": q.question, "url": q.url, "seen": q.seen} for q in chosen[:GOAL_QUESTIONS]],
        "questions_total": len(chosen),
    }


@router.get("/blogs")
def blogs(request: Request, session: Session = Depends(get_session)) -> list[dict]:
    """Every post on the calendar with its goal: what the blog builder shows, for the Search Console property set now."""
    terms, _ = latest_terms(session, current_site(request, session))
    every = terms_for(request, session)
    questions = list(session.exec(select(ContentQuestion).where(ContentQuestion.status.in_(("new", "saved", "used")))).all())  # type: ignore[attr-defined]
    searches = {row.phrase: row.searches for row in session.exec(select(SeoVolume)).all()}
    answers: dict[int, list[str]] = {}
    for idea in session.exec(select(SeoTitleIdea).where(SeoTitleIdea.post_id.is_not(None))).all():  # type: ignore[union-attr]
        try:
            answers.setdefault(idea.post_id, []).extend(json.loads(idea.answers or "[]"))  # type: ignore[arg-type]
        except ValueError:
            pass
    posts = list(session.exec(select(SeoPost)).all())
    posts.sort(key=lambda post: (post.status == "published", post.due or "9999", post.id or 0))
    return [{**post_view(post, every, body=True), "goal": goal_of(post, terms, questions, searches, answers.get(post.id or 0, []))} for post in posts]
