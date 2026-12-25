"""Event names are tidied: no space before a comma, and a place tucked onto the name moves to the city."""

from issue_radar.conferences import event_name


def test_place_on_the_name_moves_to_the_city():
    assert event_name("International AI Expo , Paris, France", "France") == ("International AI Expo", "Paris")


def test_a_plain_name_is_kept():
    assert event_name("AI Agents Forum", "France") == ("AI Agents Forum", "")
    assert event_name("AI Expo , USA", "United States") == ("AI Expo, USA", "")


def test_only_a_place_is_taken_for_the_city():
    said = "Data, Cloud and Automation Summit, France"
    assert event_name(said, "France") == ("Data, Cloud and Automation Summit", "")
    assert event_name("AI Agents Summit, Lyon, France", "France") == ("AI Agents Summit", "Lyon")
