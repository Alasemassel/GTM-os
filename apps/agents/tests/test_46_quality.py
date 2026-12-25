"""Web pages that are not complaints stay out of Issue Radar; undated complaints stay out of trends."""

from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from issue_radar.agents import RawComplaint
from issue_radar.agents.reddit import reddit_url
from issue_radar.agents.sweep import passages
from issue_radar.dashboard import daily_counts
from issue_radar.main import create_app
from issue_radar.models import Complaint, TrackedApp, utcnow
from issue_radar.quality import fix_mojibake, reads_like_a_complaint, undated
from issue_radar.pipeline import content_hash
from issue_radar.repair import fix_reddit_links, repair_complaints


def test_a_complaint_is_someones_experience_a_report_or_incident_news():
    assert reads_like_a_complaint("I waited 9 days for my support ticket at Zapier and support never answered.")
    assert reads_like_a_complaint("Customers complain that Make.com retries failed scenarios for weeks.")
    assert reads_like_a_complaint("Zapier confirms data breach after wave of phishing emails.")


def test_publisher_copy_terms_tables_and_error_pages_are_not_complaints():
    assert not reads_like_a_complaint("Lindy App Review 2026: Features, Fees, and Ratings. Lindy remains one of the easiest apps.")
    assert not reads_like_a_complaint("After the Campaign Period ends, your Qualifying Deposit has Settled, and fees apply.")
    assert not reads_like_a_complaint("| Issue | Complaints | Share |\n| --- | --- | --- |\n| Incorrect information | 3,328 | 40% |")
    assert not reads_like_a_complaint("Microsoft is not a single-product company. A customer may interact with Copilot Studio or Power Automate.")
    assert not reads_like_a_complaint("Title: Is Zapier down or not working? I can tell you the current status.")


def test_strict_passages_drop_publisher_copy_but_forums_keep_it_loose():
    page = "Zapier App Review 2026: Features, Pricing, and Plans. The task limits are too expensive and slow.\n\n" \
           "My Zapier zap failed twice in 2 weeks and the extra tasks were never explained to me."
    assert len(passages(page)) == 2
    assert passages(page, strict=True) == ["My Zapier zap failed twice in 2 weeks and the extra tasks were never explained to me."]


def test_garbled_characters_are_mended():
    assert fix_mojibake("haven�t touched it") == "haven't touched it"
    assert fix_mojibake("Hyko � AI agents") == "Hyko - AI agents"
    assert fix_mojibake("plain text") == "plain text"


def test_undated_complaints_are_left_out_of_the_daily_trace():
    now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
    assert undated(now - timedelta(minutes=5), now)
    assert not undated(now - timedelta(days=2), now)
    rows = [
        Complaint(app_id=1, source="web", posted_at=now, found_at=now, text="x", content_hash="a"),
        Complaint(app_id=1, source="reddit", posted_at=now - timedelta(days=1), found_at=now, text="y", content_hash="b"),
    ]
    assert daily_counts(rows, now.date())[-2:] == [1, 0]


def test_repair_reports_first_and_changes_only_when_applied():
    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        zapier = TrackedApp(name="Zapier", name_key="zapier")
        session.add(zapier)
        session.commit()
        session.add_all([
            Complaint(app_id=zapier.id, source="web", posted_at=utcnow(), text="Zapier App Review 2026: Features, Fees, and Ratings", content_hash="j"),
            Complaint(app_id=zapier.id, source="web", posted_at=utcnow(), text="My Zapier zap failed twice", content_hash="k"),
            Complaint(app_id=zapier.id, source="app_store", posted_at=utcnow(), text="Fees, fees, fees", content_hash="s"),
        ])
        session.commit()
        report = repair_complaints(session)
        assert (report["not_complaints"], report["applied"]) == (1, False)
        assert len(session.exec(Complaint.__table__.select()).all()) == 3
        repair_complaints(session, apply=True)
        assert len(session.exec(Complaint.__table__.select()).all()) == 2


def test_reddit_links_are_built_once_and_broken_ones_are_mended():
    assert reddit_url("/r/x/comments/1/a/") == "https://www.reddit.com/r/x/comments/1/a/"
    assert reddit_url("https://www.reddit.com/r/x/comments/1/a/") == "https://www.reddit.com/r/x/comments/1/a/"
    app = create_app("sqlite://")
    with Session(app.state.engine) as session:
        zapier = TrackedApp(name="Zapier", name_key="zapier")
        session.add(zapier)
        session.commit()
        broken = "https://www.reddit.comhttps://www.reddit.com/r/x/comments/1/a/"
        session.add(Complaint(app_id=zapier.id, source="reddit", posted_at=utcnow(), text="My zap failed", url=broken, content_hash="old"))
        session.commit()
        assert fix_reddit_links(session)["fixed"] == 1
        fix_reddit_links(session, apply=True)
        row = session.exec(Complaint.__table__.select()).one()
        good = "https://www.reddit.com/r/x/comments/1/a/"
        assert row.url == good
        # The next run finds the same post at the mended address and recognises it.
        assert row.content_hash == content_hash(zapier.id, "reddit", RawComplaint(url=good, author="", posted_at=utcnow(), text="My zap failed", summary=""))
