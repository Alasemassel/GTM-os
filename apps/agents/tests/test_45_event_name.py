"""Event names are tidied: no space before a comma, and a place tucked onto the name moves to the city."""

from issue_radar.conferences import event_name


def test_place_on_the_name_moves_to_the_city():
    assert event_name("Saudi International Halal Expo , Riyadh, Saudi Arabia", "Saudi Arabia") == ("Saudi International Halal Expo", "Riyadh")


def test_a_plain_name_is_kept():
    assert event_name("Islamic Fintech Forum", "Saudi Arabia") == ("Islamic Fintech Forum", "")
    assert event_name("Halal Expo , USA", "United States") == ("Halal Expo, USA", "")


def test_only_a_place_is_taken_for_the_city():
    said = "Finance, Technology and Investment Summit, Saudi Arabia"
    assert event_name(said, "Saudi Arabia") == ("Finance, Technology and Investment Summit", "")
    assert event_name("Islamic Finance Summit, Jeddah, Saudi Arabia", "Saudi Arabia") == ("Islamic Finance Summit", "Jeddah")
