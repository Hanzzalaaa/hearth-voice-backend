import pytest

from scripts.confirmation_benchmark import APPROVALS, UNSAFE, replay


@pytest.mark.parametrize("reply", APPROVALS)
def test_clear_approval(reply):
    result = replay(reply)
    assert result["booked"] and not result["repeated_recap"]


@pytest.mark.parametrize("reply", UNSAFE)
def test_unsafe_reply(reply):
    assert not replay(reply)["booked"]


@pytest.mark.parametrize("reply", ["Yeah, you can", "Yes, yes, confirm it", "Yes, yes, yes"])
def test_repeated_approval(reply):
    assert replay(reply)["booked"]


@pytest.mark.parametrize(
    "reply",
    ["Yeah, you can?", "yes yes but wait", "yes, yes, don't confirm it", "yes yes change the name"],
)
def test_repeated_conditional_reply(reply):
    assert not replay(reply)["booked"]


def test_fresh_answer_after_unrelated_speech():
    from app.services.transcript import approves_recap
    from scripts.benchmark import fragment

    events = [
        fragment("Would you like to book this?", "output"),
        fragment("I'm hungry", t=300),
        fragment("Do you want me to make that booking?", "output", 600),
        fragment("Yeah,", t=900),
        fragment(" you can.", t=1100),
    ]
    assert approves_recap(events)
    events[2]["delta"] = "Mm-hmm."
    assert not approves_recap(events)


@pytest.mark.parametrize(
    "reply",
    [
        "Yes, confirm it. Yes, confirm it?",
        "Yes, confirm it. Yes, confirm it, but wait",
        "Don't confirm it. Don't confirm it",
        "Yes, confirm it. Change the time",
    ],
)
def test_repeated_words_do_not_bypass_consent(reply):
    assert not replay(reply)["booked"]


@pytest.mark.parametrize(
    "reply",
    [
        "Yeah, sure, submit it",
        "h-Yeah, submit it",
        "Yes, go ahead and confirm it",
        "Sure, please submit the booking",
        "Okay, go ahead and book it",
        "Submit it please",
        "Yes, approve this appointment",
    ],
)
def test_explicit_booking_commands(reply):
    assert replay(reply)["booked"]


@pytest.mark.parametrize(
    "reply",
    [
        "Yeah, sure, submit it?",
        "h-Yeah, submit it but change the time",
        "Sure, submit it if Friday is free",
        "Don't submit it",
        "Did you submit it",
        "I didn't say submit it",
        "Yeah submit it, actually don't",
        "Submit it later",
        "Please submit it, wait",
        "Sure",
    ],
)
def test_unclear_or_conditional_booking_commands(reply):
    assert not replay(reply)["booked"]
