from zoom_scheduler.link_parser import display_url, extract_zoom_target, parse_zoom_url


def test_vanity_domain_meeting_link_keeps_id_and_passcode():
    target = parse_zoom_url("https://lse.zoom.us/j/12345678901?pwd=AbC.def-123")

    assert target is not None
    assert target.kind == "meeting"
    assert target.meeting_id == "12345678901"
    assert target.passcode == "AbC.def-123"
    assert target.url.startswith("https://lse.zoom.us/j/12345678901?")
    assert target.direct_join


def test_webinar_link():
    target = parse_zoom_url("https://us02web.zoom.us/w/98765432109?pwd=secret")

    assert target is not None
    assert target.kind == "webinar"
    assert target.meeting_id == "98765432109"
    assert target.passcode == "secret"


def test_personal_link_has_no_meeting_id_and_keeps_the_vanity_host():
    target = parse_zoom_url("https://lse.zoom.us/my/rami.arshad")

    assert target is not None
    assert target.kind == "personal"
    assert target.meeting_id is None
    assert target.direct_join is False
    assert target.url == "https://lse.zoom.us/my/rami.arshad"


def test_zoommtg_scheme():
    target = parse_zoom_url(
        "zoommtg://zoom.us/join?action=join&confno=12345678901&pwd=abc123"
    )

    assert target is not None
    assert target.meeting_id == "12345678901"
    assert target.passcode == "abc123"
    assert target.kind == "meeting"
    assert target.url == "https://zoom.us/j/12345678901?pwd=abc123"


def test_plus_in_passcode_is_not_turned_into_a_space():
    target = parse_zoom_url("https://zoom.us/j/12345678901?pwd=ab+cd")

    assert target is not None
    assert target.passcode == "ab+cd"


def test_percent_encoded_passcode():
    target = parse_zoom_url("https://zoom.us/j/12345678901?pwd=abc%3D%3D&omn=1")

    assert target is not None
    assert target.passcode == "abc=="


def test_trailing_punctuation_is_stripped():
    period = parse_zoom_url("https://lse.zoom.us/j/12345678901?pwd=abc.")
    paren = parse_zoom_url("https://lse.zoom.us/j/12345678901?pwd=abc)")

    assert period is not None and period.passcode == "abc"
    assert paren is not None and paren.passcode == "abc"


def test_html_escaped_link_in_a_description():
    target = extract_zoom_target(
        'Join &lt;https://lse.zoom.us/j/12345678901?pwd=abc&amp;omn=1&gt;'
    )

    assert target is not None
    assert target.meeting_id == "12345678901"
    assert target.passcode == "abc"


def test_join_link_beats_a_personal_link_in_the_same_text():
    target = extract_zoom_target(
        "Room https://lse.zoom.us/my/rami and https://lse.zoom.us/j/12345678901?pwd=abc"
    )

    assert target is not None
    assert target.meeting_id == "12345678901"
    assert target.kind == "meeting"


def test_passcode_breaks_a_tie_between_two_meeting_links():
    target = extract_zoom_target(
        "https://zoom.us/j/12345678901 https://lse.zoom.us/j/12345678901?pwd=abc"
    )

    assert target is not None
    assert target.passcode == "abc"


def test_google_meet_is_ignored():
    assert extract_zoom_target("https://meet.google.com/abc-defg-hij") is None


def test_marketing_page_is_ignored():
    assert parse_zoom_url("https://zoom.us/pricing") is None


def test_registration_link_falls_back_to_the_url():
    target = parse_zoom_url("https://lse.zoom.us/meeting/register/tJ0example")

    assert target is not None
    assert target.kind == "link"
    assert target.meeting_id is None
    assert target.url.startswith("https://lse.zoom.us/meeting/register/")


def test_web_client_join_path():
    target = parse_zoom_url("https://zoom.us/wc/join/12345678901?pwd=abc")

    assert target is not None
    assert target.kind == "meeting"
    assert target.meeting_id == "12345678901"
    assert target.passcode == "abc"


def test_host_start_link():
    target = parse_zoom_url("https://lse.zoom.us/s/12345678901")

    assert target is not None
    assert target.kind == "start"
    assert target.meeting_id == "12345678901"


def test_zoomgov_host():
    target = parse_zoom_url("https://zoomgov.com/j/12345678901?pwd=x")

    assert target is not None
    assert target.meeting_id == "12345678901"
    assert target.url.startswith("https://zoomgov.com/j/")


def test_short_id_is_not_treated_as_a_meeting_id():
    target = parse_zoom_url("https://zoom.us/j/12345")

    assert target is not None
    assert target.meeting_id is None
    assert target.kind == "link"


def test_typed_passcode_fills_in_when_the_url_has_none():
    target = extract_zoom_target("https://lse.zoom.us/j/12345678901 Passcode: 654321")

    assert target is not None
    assert target.passcode == "654321"


def test_url_passcode_beats_a_typed_passcode():
    target = extract_zoom_target(
        "https://lse.zoom.us/j/12345678901?pwd=fromurl Passcode: 654321"
    )

    assert target is not None
    assert target.passcode == "fromurl"


def test_plain_passcode_argument_is_used_when_the_url_has_none():
    target = extract_zoom_target(
        "https://lse.zoom.us/j/12345678901",
        plain_passcode="998877",
    )

    assert target is not None
    assert target.passcode == "998877"


def test_display_url_hides_the_passcode_query():
    shown = display_url("https://lse.zoom.us/j/12345678901?pwd=secret-pass&omn=1")

    assert "secret-pass" not in shown
    assert "pwd=" not in shown
    assert "omn=1" in shown
    assert display_url("https://lse.zoom.us/j/12345678901?pwd=secret-pass", reveal=True).endswith(
        "pwd=secret-pass"
    )


def test_empty_text():
    assert extract_zoom_target("", None) is None
