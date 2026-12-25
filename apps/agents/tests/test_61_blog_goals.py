"""Every blog with the goal behind it, and the searches not worth writing for."""

import json

import pytest

from issue_radar.models import ContentQuestion, SeoPost, SeoTitleIdea, SeoVolume
from issue_radar.priorities import CTR, FORUM_SEARCHES, is_brand, worth_writing
from tests.test_58_seo_dashboard import app, pull  # noqa: F401  (app: connected to the property the pulls come from)


def question(key: str, text: str, seen: int = 1) -> ContentQuestion:
    return ContentQuestion(key=key, question=text, angle="", audience="new", topic="islamic", url=f"https://x/{key}", seen=seen, status="new")


def test_a_blog_ranking_on_page_one_aims_for_the_top_3(client, session):
    pull(session, halal_etf=(900, 7.0))
    session.add(SeoPost(title="Halal ETFs compared", keyword="halal etf", status="drafting"))
    session.commit()
    blog = client.get("/api/seo/blogs").json()[0]
    goal = blog["goal"]
    assert goal["keyword"] == "halal etf" and goal["basis"] == "google" and goal["searches"] == 900
    assert goal["position"] == 7.0 and goal["target"] == 3 and not goal["reached"]
    assert goal["extra_visitors"] == round(900 * (CTR[3] - CTR[7]))
    assert "body" in blog  # the builder checks the text, so the list carries it


def test_a_looked_up_volume_wins_and_forum_questions_count_when_nothing_else_does(client, session):
    session.add(SeoVolume(phrase="halal 401k", searches=880, location="United States"))
    session.add(question("a", "Is my halal 401k allowed?", seen=2))
    session.add(SeoPost(title="Halal 401k", keyword="halal 401k", status="planned"))
    session.add(SeoPost(title="Zakat on gold", keyword="zakat on gold", status="planned"))
    session.add(question("b", "How do I pay zakat on gold?", seen=3))
    session.commit()
    goals = {blog["keyword"]: blog["goal"] for blog in client.get("/api/seo/blogs").json()}
    assert goals["halal 401k"]["basis"] == "keyword_tool" and goals["halal 401k"]["monthly_searches"] == 880 and goals["halal 401k"]["searches"] == 880 * 3
    assert goals["zakat on gold"]["basis"] == "forums" and goals["zakat on gold"]["searches"] == 3 * FORUM_SEARCHES
    assert goals["zakat on gold"]["questions_total"] == 1 and goals["zakat on gold"]["target"] == 3
    assert goals["zakat on gold"]["extra_visitors"] == round(3 * FORUM_SEARCHES * CTR[3])


def test_the_questions_a_title_was_chosen_to_answer_come_first(client, session):
    one, two = question("a", "Is crypto halal?"), question("b", "Is bitcoin halal to hold?")
    session.add_all([one, two])
    post = SeoPost(title="Is crypto halal?", keyword="crypto halal", status="idea")
    session.add(post)
    session.commit()
    session.add(SeoTitleIdea(keyword="crypto halal", title=post.title, angle="", kind="question", answers=json.dumps(["Is bitcoin halal to hold?"]), post_id=post.id))
    session.commit()
    goal = client.get("/api/seo/blogs").json()[0]["goal"]
    assert [q["question"] for q in goal["questions"]] == ["Is bitcoin halal to hold?"]


def test_published_blogs_come_last_and_a_blog_without_a_search_has_no_goal_yet(client, session):
    session.add(SeoPost(title="Live one", keyword="halal stocks", status="published", url="https://wasat.com/blog/live"))
    session.add(SeoPost(title="No search yet", keyword="", status="idea"))
    session.commit()
    blogs = client.get("/api/seo/blogs").json()
    assert [blog["title"] for blog in blogs] == ["No search yet", "Live one"]
    assert blogs[0]["goal"]["basis"] == "none" and blogs[0]["goal"]["searches"] == 0


@pytest.mark.parametrize("typo", ["twaswatlk", "wasta", "wasat invest"])
def test_brand_typos_are_the_brand(typo):
    assert is_brand(typo)


@pytest.mark.parametrize(("query", "worth"), [
    ("halal etf", True), ("aswath damodaran", True), ("investment myths", True),
    ("aswathatvs.com", False), ("whtsaf", False), ("twaswatlk", False), ("www.example.org", False),
])
def test_only_real_searches_are_suggested(query, worth):
    assert worth_writing(query) is worth


def test_a_linkedin_search_counts_on_the_api_costs_card(client):
    import httpx

    from issue_radar.linkedin import apify_fetch
    from tests.test_53_costs import api_row

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/items"):
            return httpx.Response(200, json=[{"id": 1}, {"id": 2}, {"id": 3}])
        return httpx.Response(200, json={"data": {"id": "r1", "status": "SUCCEEDED", "defaultDatasetId": "d1"}})

    fetch = apify_fetch("token", http=httpx.Client(transport=httpx.MockTransport(answer)), pause=lambda _s: None)
    assert len(fetch({"searchQueries": ["halal investing"]})) == 3
    apify = api_row(client.get("/api/costs").json(), "apify")
    assert apify["month"]["units"] == 3 and apify["month"]["calls"] == 1
