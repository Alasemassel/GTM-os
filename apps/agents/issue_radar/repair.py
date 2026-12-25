"""Clean up complaints saved before the quality rules existed (quality.py).

Web pages that are not anyone's complaint (publisher reviews, guides, terms, tables) are removed, and garbled
characters are fixed. Reports what it would change unless `apply` is set.
"""

from sqlmodel import Session, select

from .agents import RawComplaint
from .models import Complaint
from .pipeline import content_hash
from .quality import fix_mojibake, reads_like_a_complaint

EXAMPLES = 8


def repair_complaints(session: Session, apply: bool = False) -> dict:
    rows = session.exec(select(Complaint)).all()
    junk = [row for row in rows if row.source == "web" and not reads_like_a_complaint(row.text)]
    junk_ids = {row.id for row in junk}
    garbled = [row for row in rows if row.id not in junk_ids and (fix_mojibake(row.text) != row.text or fix_mojibake(row.summary) != row.summary)]
    report = {
        "checked": len(rows),
        "not_complaints": len(junk),
        "garbled": len(garbled),
        "examples": [row.text[:160] for row in junk[:EXAMPLES]],
        "applied": apply,
    }
    if apply:
        for row in junk:
            session.delete(row)
        for row in garbled:
            row.text, row.summary = fix_mojibake(row.text), fix_mojibake(row.summary)
            session.add(row)
        session.commit()
    return report


BROKEN_REDDIT = "https://www.reddit.comhttp"


def fix_reddit_links(session: Session, apply: bool = False) -> dict:
    """Reddit links saved as "https://www.reddit.comhttps://www.reddit.com/r/...": the address is mended, and so is the
    fingerprint that keeps the next run from saving the complaint again (it includes the address). A complaint whose
    mended fingerprint is already stored is the same post saved twice: the broken copy is removed."""
    broken = session.exec(select(Complaint).where(Complaint.url.startswith(BROKEN_REDDIT))).all()
    stored = set(session.exec(select(Complaint.content_hash)).all())
    fixed = twins = 0
    for row in broken:
        url = row.url[len("https://www.reddit.com"):]
        digest = content_hash(row.app_id, row.source, RawComplaint(url=url, author="", posted_at=row.posted_at, text=row.text, summary=row.summary))
        if digest in stored:
            twins += 1
            if apply:
                session.delete(row)
            continue
        fixed += 1
        stored.add(digest)
        if apply:
            row.url, row.content_hash = url, digest
            session.add(row)
    if apply:
        session.commit()
    return {"broken": len(broken), "fixed": fixed, "twins": twins, "applied": apply}
