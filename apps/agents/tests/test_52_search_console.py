"""Content priorities: Search Console's searches joined with the forum questions, ranked by what to make first."""

import base64
import json
from datetime import date

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from issue_radar import settings
from issue_radar.main import create_app
from issue_radar.models import ContentQuestion, SearchConsolePull, SearchTerm
from issue_radar.priorities import build, ctr_at, matches, words
from issue_radar.search_console import Row, SearchConsoleClient, SearchConsoleRefused, run_pull, signed_assertion, totals, window

PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KEY = {
    "type": "service_account",
    "client_email": "reader@project.iam.gserviceaccount.com",
    "private_key_id": "abc",
    "private_key": PRIVATE.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode(),
    "token_uri": "https://oauth2.googleapis.com/token",
}
KEY_JSON = json.dumps(KEY)


def question(qid: int, text: str, seen: int = 1, topic: str = "automation", status: str = "new") -> ContentQuestion:
    return ContentQuestion(id=qid, key=f"k{qid}", question=text, audience="Department leaders", topic=topic, url=f"https://reddit.com/{qid}", seen=seen, status=status)


def term(query: str, impressions: int, position: float, clicks: int = 0, page: str = "https://hyko.ai/p") -> SearchTerm:
    return SearchTerm(query=query, impressions=impressions, position=position, clicks=clicks, page=page)


class FakeSource:
    site = "sc-domain:hyko.ai"

    def __init__(self, rows=None, error=None):
        self._rows, self.error = rows or [], error

    def rows(self, start, end):
        if self.error:
            raise self.error
        return self._rows


# Matching


def test_words_normalise_spellings_and_plurals():
    assert words("Are no-code agents self-hosted?") == words("nocode agent selfhosted")
    assert words("low code e-mail agent") == words("lowcode email agents")
    assert "invoice" in words("Automate the invoices")


def test_a_search_matches_a_question_holding_its_words():
    asked = words("How do I automate invoice reconciliation at work?")
    assert matches(words("automate invoices"), asked)
    assert matches(words("how to automate invoice reconciliation"), asked)
    assert matches(words("automate invoice reconciliation software"), asked)  # all but one word
    assert not matches(words("invoice template"), asked)
    assert not matches(words("invoice template download"), asked)
    assert not matches(words(""), asked)


# Priorities


def test_a_question_nobody_finds_you_for_is_to_write():
    [topic] = build([question(1, "How do I automate my weekly report?", seen=3)], [])
    assert topic["action"] == "write"
    assert topic["google"]["position"] is None
    # no Google data: 3 sightings estimate 75 searches; a page in the top 3 gets 11% of them
    assert topic["breakdown"]["basis"] == "forums" and topic["breakdown"]["demand"] == 75
    assert topic["score"] == pytest.approx(75 * 0.11, abs=0.06)


def test_questions_and_searches_join_into_one_topic():
    topics = build(
        [question(1, "Can an AI agent do invoice reconciliation?", seen=2), question(2, "How do I automate invoice reconciliation in Sheets?")],
        [term("invoice reconciliation ai", 1000, 8.0, clicks=20, page="https://hyko.ai/invoices"), term("automate invoice reconciliation", 200, 12.0)],
    )
    [topic] = topics
    assert topic["action"] == "improve"
    assert topic["forum"] == {"questions": 2, "seen": 3}
    assert topic["google"]["impressions"] == 1200
    assert topic["google"]["position"] == pytest.approx(8.7, abs=0.1)
    assert topic["page"] == "https://hyko.ai/invoices"
    assert topic["title"] == "Can an AI agent do invoice reconciliation?"
    # 1,200 measured searches beat the forum estimate of 75; climbing from 8.7 to 3rd lifts the click rate to 11%
    assert topic["breakdown"]["basis"] == "google" and topic["breakdown"]["demand"] == 1200
    assert topic["score"] == pytest.approx(1200 * (0.11 - ctr_at(8.7)), abs=0.2)


def test_actions_follow_position():
    found = {topic["title"]: topic["action"] for topic in build(
        [question(1, "Is an AI agent builder worth it?"), question(2, "What is agentic AI?"), question(3, "Is n8n self-hosted free?")],
        [term("ai agent builder", 500, 2.0), term("what is agentic ai", 300, 15.0), term("n8n self hosted", 100, 45.0)],
    )}
    assert found == {"Is an AI agent builder worth it?": "winning", "What is agentic AI?": "improve", "Is n8n self-hosted free?": "write"}


def test_searches_no_question_asks_stand_alone_and_brand_searches_are_left_out():
    topics = build([], [term("ai agent for recruiting", 400, 18.0), term("hyko app", 900, 1.0), term("tiny search", 3, 40.0)])
    assert [topic["title"] for topic in topics] == ["ai agent for recruiting"]
    assert topics[0]["kind"] == "search"


def test_used_and_dismissed_questions_are_left_out():
    assert build([question(1, "Can AI do my invoicing?", status="used"), question(2, "Is Zapier worth it?", status="dismissed")], []) == []


def test_a_broad_search_does_not_merge_unrelated_questions():
    asked = [question(n, f"Can an AI agent handle {thing}?") for n, thing in enumerate(["invoicing", "recruiting", "onboarding", "reporting", "scheduling", "support", "sales"], start=1)]
    topics = build(asked, [term("ai agent", 5000, 25.0)])
    assert sum(1 for topic in topics if topic["kind"] == "questions") == 7
    broad = next(topic for topic in topics if topic["kind"] == "search")
    assert broad["title"] == "ai agent"
    assert len(broad["questions"]) > 0


# The Search Console client


def test_the_token_is_signed_with_the_service_accounts_key():
    jwt = signed_assertion(KEY, now=1000)
    head, claims, signature = jwt.split(".")
    pad = lambda part: base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    body = json.loads(pad(claims))
    assert body["iss"] == KEY["client_email"] and body["exp"] == 4600 and "webmasters.readonly" in body["scope"]
    PRIVATE.public_key().verify(pad(signature), f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())


def google(responses: dict):
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "tok"})
        return responses["query"](request)

    return httpx.Client(transport=httpx.MockTransport(handle)), calls


def test_the_client_reads_searches_by_query_and_page():
    http, calls = google({"query": lambda request: httpx.Response(200, json={"rows": [{"keys": ["invoice reconciliation ai", "https://hyko.ai/a"], "clicks": 3, "impressions": 90, "position": 7.5}]})})
    rows = SearchConsoleClient(KEY_JSON, "sc-domain:hyko.ai", http).rows(date(2026, 9, 1), date(2026, 11, 29))
    assert rows == [Row("invoice reconciliation ai", "https://hyko.ai/a", 3, 90, 7.5)]
    query = calls[-1]
    assert "sc-domain%3Ahyko.ai" in str(query.url)
    assert query.headers["Authorization"] == "Bearer tok"
    assert json.loads(query.content)["dimensions"] == ["query", "page"]


def test_a_refusal_says_who_to_add():
    http, _ = google({"query": lambda request: httpx.Response(403, json={"error": {"message": "User does not have sufficient permission"}})})
    with pytest.raises(SearchConsoleRefused, match="reader@project.iam.gserviceaccount.com"):
        SearchConsoleClient(KEY_JSON, "sc-domain:hyko.ai", http).rows(date(2026, 9, 1), date(2026, 11, 29))


def test_totals_keep_one_row_per_search():
    [kept] = totals([Row("AI agent builder", "https://hyko.ai/a", 3, 100, 5.0), Row("ai  agent builder", "https://hyko.ai/b", 1, 300, 9.0)])
    assert (kept.query, kept.clicks, kept.impressions, kept.position, kept.page) == ("ai agent builder", 4, 400, 8.0, "https://hyko.ai/b")


def test_the_window_ends_three_days_back_and_spans_90_days():
    start, end = window(date(2026, 12, 19))
    assert end == date(2026, 12, 16) and (end - start).days == 89


def test_a_pull_replaces_the_searches_before_it(session):
    session.add(term("old search", 5, 3.0))
    session.commit()
    pull = SearchConsolePull()
    session.add(pull)
    session.commit()
    done = run_pull(session, FakeSource([Row("ai agent builder", "https://hyko.ai/", 2, 40, 3.0)]), pull, today=date(2026, 12, 19))
    assert done.status == "completed" and done.rows == 1 and done.end_date == "2026-12-16"
    assert [found.query for found in session.exec(select(SearchTerm)).all()] == ["ai agent builder"]


def test_a_failed_pull_keeps_the_searches_it_had(session):
    session.add(term("old search", 5, 3.0))
    pull = SearchConsolePull()
    session.add(pull)
    session.commit()
    done = run_pull(session, FakeSource(error=SearchConsoleRefused("No access.")), pull)
    assert (done.status, done.error) == ("failed", "No access.")
    assert len(session.exec(select(SearchTerm)).all()) == 1


# Settings


def test_settings_check_the_key_and_name_the_property(session):
    with pytest.raises(settings.InvalidSetting, match="service account"):
        settings.update(session, {"search_console_key": '{"type": "user"}'})
    with pytest.raises(settings.InvalidSetting, match="JSON key"):
        settings.update(session, {"search_console_key": "not json"})
    saved = settings.update(session, {"search_console_key": KEY_JSON, "search_console_site": "www.Hyko.ai"})
    assert saved.search_console_site == "sc-domain:hyko.ai"
    assert settings.update(session, {"search_console_site": "https://hyko.ai"}).search_console_site == "https://hyko.ai/"
    assert settings.view(session)["search_console_key"]["set"] is True


def test_the_property_can_come_from_the_environment(session, monkeypatch):
    monkeypatch.setenv("SEARCH_CONSOLE_SITE", "sc-domain:hyko.ai")
    assert settings.read(session).search_console_site == "sc-domain:hyko.ai"


# Routes


@pytest.fixture()
def connected():
    source = FakeSource([Row("invoice reconciliation ai", "https://hyko.ai/invoices", 10, 800, 9.0), Row("hyko", "https://hyko.ai/", 50, 60, 1.0)])
    app = create_app(database_url="sqlite://", search_console_factory=lambda _session: source)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield client, app


def test_not_connected_until_the_settings_are_set(client):
    status = client.get("/api/seo/status").json()
    assert status["connected"] is False and status["pull"] is None
    assert client.post("/api/seo/pulls").status_code == 409
    client.put("/api/settings", json={"search_console_key": KEY_JSON, "search_console_site": "hyko.ai"})
    status = client.get("/api/seo/status").json()
    assert status["connected"] is True
    assert status["site"] == "sc-domain:hyko.ai"
    assert status["service_email"] == KEY["client_email"]


def test_a_pull_then_priorities_join_both(connected):
    client, app = connected
    with Session(app.state.engine) as db:
        db.add(question(1, "Can an AI agent do invoice reconciliation?", seen=2))
        db.commit()
    assert client.post("/api/seo/pulls").status_code == 202
    status = client.get("/api/seo/status").json()
    assert status["pull"]["status"] == "completed" and status["pull"]["rows"] == 2
    body = client.get("/api/seo/priorities").json()
    assert body["counts"] == {"write": 0, "improve": 1, "winning": 0}
    [topic] = body["topics"]
    assert topic["title"] == "Can an AI agent do invoice reconciliation?" and topic["terms"][0]["query"] == "invoice reconciliation ai"
    assert client.get("/api/seo/priorities", params={"action": "write"}).json()["topics"] == []
    csv = client.get("/api/seo/priorities.csv").text.splitlines()
    assert csv[0].startswith("rank,topic,action") and "invoice reconciliation ai" in csv[1]


def test_a_hibernating_content_agent_does_not_pull(connected):
    client, _ = connected
    client.put("/api/agents/content/hibernate")
    assert client.post("/api/seo/pulls").status_code == 409


# Review fixes


def test_the_token_always_goes_to_google_whatever_the_key_says():
    http, calls = google({"query": lambda request: httpx.Response(200, json={"rows": []})})
    edited = json.dumps({**KEY, "token_uri": "https://attacker.example/token"})
    SearchConsoleClient(edited, "sc-domain:hyko.ai", http).rows(date(2026, 9, 1), date(2026, 11, 29))
    assert calls[0].url.host == "oauth2.googleapis.com"
    claims = signed_assertion({**KEY, "token_uri": "https://attacker.example/token"}, now=1).split(".")[1]
    assert json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))["aud"] == "https://oauth2.googleapis.com/token"


def test_a_refused_key_keeps_googles_reason():
    def handle(request):
        return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Invalid JWT Signature."})

    client = SearchConsoleClient(KEY_JSON, "sc-domain:hyko.ai", httpx.Client(transport=httpx.MockTransport(handle)))
    with pytest.raises(SearchConsoleRefused, match="invalid_grant: Invalid JWT Signature") as refused:
        client.token()
    assert "create a new JSON key" not in str(refused.value)  # Google's reason says what's wrong; the guess is for when it doesn't


def test_a_refused_key_with_no_reason_suggests_a_new_key():
    client = SearchConsoleClient(KEY_JSON, "sc-domain:hyko.ai", httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(400))))
    with pytest.raises(SearchConsoleRefused, match="create a new JSON key"):
        client.token()


def test_the_page_is_the_one_with_most_impressions_in_total():
    rows = [Row("AI agent", "https://hyko.ai/a", 0, 100, 3.0), Row("ai agent", "https://hyko.ai/a", 0, 100, 3.0), Row("ai agent", "https://hyko.ai/b", 0, 150, 3.0)]
    assert totals(rows)[0].page == "https://hyko.ai/a"


def test_long_searches_are_kept_whole():
    long = ("workflow " * 27) + "report"
    kept = totals([Row(f"{long} agent", "https://hyko.ai/", 0, 1, 9.0), Row(f"{long} zap", "https://hyko.ai/", 0, 1, 9.0)])
    assert len({term.query for term in kept}) == 2


def test_a_brand_search_is_the_brand_as_a_word():
    titles = [topic["title"] for topic in build([], [term("hyper automation tools", 400, 18.0), term("hyko app", 900, 1.0)])]
    assert titles == ["hyper automation tools"]  # a word that only looks like the name is not the brand


def test_a_broad_topic_counts_every_question_it_touches():
    asked = [question(n, f"Can an AI agent handle {thing}?") for n, thing in enumerate(["invoicing", "recruiting", "onboarding", "reporting", "scheduling", "support", "sales", "bookkeeping", "research"], start=1)]
    broad = next(topic for topic in build(asked, [term("ai agent", 100, 40.0)]) if topic["kind"] == "search")
    assert broad["forum"]["seen"] == 9 and broad["breakdown"]["demand"] == 25 * 9  # the forums show more demand than Google's 100
    assert broad["score"] == pytest.approx(25 * 9 * 0.11, abs=0.06)  # position 40 gets no clicks now
    assert len(broad["questions"]) == 8  # shown


def test_an_interrupted_pull_is_closed_at_start(tmp_path):
    url = f"sqlite:///{tmp_path / 'radar.db'}"
    first = create_app(database_url=url)
    with Session(first.state.engine) as db:
        db.add(SearchConsolePull(status="running"))
        db.commit()
    again = create_app(database_url=url)
    with Session(again.state.engine) as db:
        [pull] = db.exec(select(SearchConsolePull)).all()
        assert pull.status == "failed" and "restarted" in pull.error and pull.finished_at is not None


def test_filters_apply_before_the_limit(monkeypatch, connected):
    client, app = connected
    import issue_radar.routes_seo as routes

    monkeypatch.setattr(routes, "LIMIT", 1)
    with Session(app.state.engine) as db:
        db.add(question(1, "Can an AI agent do my invoicing?", seen=9, topic="automation"))
        db.add(question(2, "Should I self-host my AI models?", seen=1, topic="sovereignty"))
        db.commit()
    assert [item["title"] for item in client.get("/api/seo/priorities", params={"topic": "sovereignty"}).json()["topics"]] == ["Should I self-host my AI models?"]
    assert len(client.get("/api/seo/priorities").json()["topics"]) == 1


def test_the_csv_never_starts_a_cell_with_a_formula(connected):
    client, app = connected
    with Session(app.state.engine) as db:
        db.add(question(1, "=HYPERLINK(\"x\") can an agent do this?", seen=3))
        db.commit()
    text = client.get("/api/seo/priorities.csv").text
    assert "'=HYPERLINK" in text and ",=HYPERLINK" not in text and ',"=HYPERLINK' not in text


def test_searches_from_another_property_are_not_shown_under_the_new_one():
    current = {"site": "sc-domain:hyko.ai"}

    class Switchable(FakeSource):
        @property
        def site(self):
            return current["site"]

    source = Switchable([Row("invoice reconciliation ai", "https://hyko.ai/invoices", 10, 800, 9.0)])
    app = create_app(database_url="sqlite://", search_console_factory=lambda _session: source)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        client.post("/api/seo/pulls")
        assert client.get("/api/seo/status").json()["stale"] is False
        assert client.get("/api/seo/priorities").json()["topics"]
        assert client.get("/api/seo/status").json()["pull"]["site"] == "sc-domain:hyko.ai"
        current["site"] = "sc-domain:other.com"
        assert client.get("/api/seo/status").json()["stale"] is True
        assert client.get("/api/seo/priorities").json()["topics"] == []
        current["site"] = "sc-domain:hyko.ai"  # switching back shows them again
        assert client.get("/api/seo/priorities").json()["topics"]


def test_only_the_checked_pulls_searches_are_used(connected):
    client, app = connected
    client.post("/api/seo/pulls")
    with Session(app.state.engine) as db:
        db.add(SearchTerm(query="is zapier worth it", impressions=500, position=12.0, pull_id=None))  # not from the checked pull
        db.commit()
    titles = [item["title"] for item in client.get("/api/seo/priorities").json()["topics"]]
    assert "is zapier worth it" not in titles


def test_the_database_allows_one_running_pull(app):
    import sqlalchemy.exc

    with Session(app.state.engine) as db:
        db.add(SearchConsolePull(status="running"))
        db.commit()
        db.add(SearchConsolePull(status="running"))
        with pytest.raises(sqlalchemy.exc.IntegrityError):
            db.commit()
        db.rollback()
        db.add(SearchConsolePull(status="completed"))
        db.add(SearchConsolePull(status="completed"))
        db.commit()  # finished pulls are not limited


def test_a_read_another_live_process_owns_is_not_closed_at_start(tmp_path):
    """A script opening the live database (repair, compare) must not close the server's read in progress."""
    import os
    from datetime import timedelta

    from issue_radar.models import utcnow

    url = f"sqlite:///{tmp_path / 'radar.db'}"
    first = create_app(database_url=url)
    with Session(first.state.engine) as db:
        db.add(SearchConsolePull(status="running", owner=os.getppid()))  # a live process that isn't this one
        db.commit()
    create_app(database_url=url)
    with Session(first.state.engine) as db:
        [pull] = db.exec(select(SearchConsolePull)).all()
        assert pull.status == "running"
        pull.started_at = utcnow() - timedelta(hours=2)  # stuck: closed whoever owns it
        db.add(pull)
        db.commit()
    create_app(database_url=url)
    with Session(first.state.engine) as db:
        assert db.exec(select(SearchConsolePull)).one().status == "failed"


def test_a_read_whose_process_is_gone_or_is_this_one_is_closed_at_start(tmp_path):
    import os
    import subprocess
    import sys

    gone = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True).stdout.strip()
    url = f"sqlite:///{tmp_path / 'radar.db'}"
    first = create_app(database_url=url)
    with Session(first.state.engine) as db:
        db.add(SearchConsolePull(status="failed", owner=int(gone)))
        db.add(SearchConsolePull(status="running", owner=int(gone)))
        db.commit()
    create_app(database_url=url)
    with Session(first.state.engine) as db:
        db.add(SearchConsolePull(status="running", owner=os.getpid()))
        db.commit()
    create_app(database_url=url)
    with Session(first.state.engine) as db:
        assert [pull.status for pull in db.exec(select(SearchConsolePull)).all()] == ["failed", "failed", "failed"]


def test_a_new_read_records_its_process():
    import os

    source = FakeSource([Row("invoice reconciliation ai", "https://hyko.ai/invoices", 10, 800, 9.0)])
    app = create_app(database_url="sqlite://", search_console_factory=lambda _session: source)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        client.post("/api/seo/pulls")
    with Session(app.state.engine) as db:
        assert db.exec(select(SearchConsolePull)).one().owner == os.getpid()


@pytest.mark.sqlite_only
def test_a_database_from_before_reads_named_their_property_still_opens(tmp_path):
    import sqlite3

    path = tmp_path / "radar.db"
    create_app(database_url=f"sqlite:///{path}")
    with sqlite3.connect(path) as db:  # the table as the first version made it
        db.execute("DROP TABLE search_console_pull")
        db.execute("CREATE TABLE search_console_pull (id INTEGER PRIMARY KEY, started_at DATETIME NOT NULL, finished_at DATETIME, "
                   "status VARCHAR NOT NULL, start_date VARCHAR NOT NULL, end_date VARCHAR NOT NULL, rows INTEGER NOT NULL, error VARCHAR NOT NULL)")
        db.execute("INSERT INTO search_console_pull VALUES (1, '2026-12-01 10:00:00', '2026-12-01 10:01:00', 'completed', '2026-09-01', '2026-11-30', 40, '')")
    app = create_app(database_url=f"sqlite:///{path}")
    with Session(app.state.engine) as db:
        [pull] = db.exec(select(SearchConsolePull)).all()
        assert (pull.status, pull.site, pull.owner) == ("completed", "", 0)


def test_click_rates_follow_the_published_curve():
    assert ctr_at(None) == 0 and ctr_at(1) == 0.285 and ctr_at(3) == 0.11 and ctr_at(10) == 0.025
    assert ctr_at(4.5) == pytest.approx((0.08 + 0.072) / 2)
    assert ctr_at(15) == 0.01 and ctr_at(25) == 0
    assert all(ctr_at(p / 10) >= ctr_at((p + 1) / 10) for p in range(10, 300))  # never rises as you fall


def test_a_close_page_outscores_a_bigger_topic_you_already_win():
    topics = {topic["title"]: topic for topic in build(
        [question(1, "Is an AI agent builder worth it?"), question(2, "What is agentic AI?")],
        [term("ai agent builder", 2000, 1.0), term("what is agentic ai", 300, 6.0)],
    )}
    assert topics["Is an AI agent builder worth it?"]["score"] == 0  # already first
    assert topics["What is agentic AI?"]["score"] == pytest.approx(300 * (0.11 - 0.051), abs=0.1)
    assert topics["What is agentic AI?"]["breakdown"]["target"] == 3
