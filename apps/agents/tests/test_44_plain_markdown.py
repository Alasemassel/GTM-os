"""Complaints are shown as plain text, so Markdown from scraped pages is removed when they are saved."""

from issue_radar.quality import plain_markdown


def test_headings_links_and_bold_become_plain_text():
    assert plain_markdown("## How Do I Open An Account? You can begin") == "How Do I Open An Account? You can begin"
    assert plain_markdown("cannot be trusted**](https://se.trustpilot.com/reviews/1)") == "cannot be trusted"
    assert plain_markdown("see [the review](https://x.com/r) here") == "see the review here"
    assert plain_markdown("it is **really** slow") == "it is really slow"
    assert plain_markdown("lutely cannot be trusted**") == "lutely cannot be trusted"


def test_plain_text_is_left_alone():
    assert plain_markdown("2 * 3 = 6, rated 1/5 #fail") == "2 * 3 = 6, rated 1/5 #fail"
