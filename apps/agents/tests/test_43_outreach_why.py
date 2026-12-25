"""Outreach cards never show the model's view of the search: no "the result", no "Result 14"."""

from issue_radar.outreach import PROMPT, plain_why


def test_result_numbers_and_the_result_become_its_page():
    assert plain_why("Result 14 describes youth programs.") == "Its page describes youth programs."
    assert plain_why("Results 3 and 5 mention a youth night.") == "Its pages mention a youth night."
    assert plain_why("Big school, but the result shows no events.") == "Big school, but its page shows no events."
    assert plain_why("Strong. The result shows a youth night.") == "Strong. Its page shows a youth night."


def test_the_prompt_asks_for_its_page():
    assert 'never "the result" or a result\'s number' in PROMPT


def test_a_bare_result_at_the_start_and_plural_results_too():
    assert plain_why("Result mentions youth programs.") == "Its page mentions youth programs."
    assert plain_why("Good, but the results show no events.") == "Good, but its pages show no events."
    assert plain_why("A separate result describes a gym.") == "Another page describes a gym."
