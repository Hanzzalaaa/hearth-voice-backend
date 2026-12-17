import asyncio
from unittest.mock import AsyncMock

import pytest

from app.schemas.booking import Decision
from app.services.booking import Booking
from scripts.benchmark import delegation, fragment, trial


def decide(action="review", name="Sam"):
    return Decision(
        action=action, name=name, service="Plumbing", date="2099-01-02", time="14:00", question=None
    )


def controller(*answers):
    return Booking("s", AsyncMock(side_effect=answers), AsyncMock(), AsyncMock(), delay=0)


async def turn(b, text, i):
    await b.event(fragment(text, t=i * 200))
    await b.event(delegation(i))
    await b.current


async def test_booking_and_duplicate():
    b = controller(decide(), decide("confirm"))
    await turn(b, "Sam plumbing January 2nd 2099 at two pm", 1)
    assert not b.record
    await b.event(fragment("Sam, plumbing January 2 at 2pm. Confirm?", "output", 310))
    await turn(b, "yes", 2)
    assert b.record["reference"] and b.record["name"] == "Sam"
    initial = b.record.copy()
    await b.event(delegation(2))
    await turn(b, "yes", 3)
    assert b.record == initial and b.decide.await_count == 2


async def test_name_correction():
    b = controller(decide(name="Alex"), decide("confirm"))
    await turn(b, "Alex plumbing", 1)
    await b.event(fragment("Alex?", "output", 310))
    await turn(b, "Actually Sam", 2)
    assert b.draft["name"] == "Sam" and not b.record
    assert b.decide.await_args.args[0]["draft"]["name"] == "Alex"


async def test_overlap():
    result = await trial()
    assert result["sent"] == ["2"] and result["name"] == "Sam"


async def test_unclear_and_replay():
    b = controller(
        Decision(action="ask", question="What time?", name=None, service=None, date=None, time=None)
    )
    e = dict(fragment("uh"), event_id="abc")
    await b.event(e)
    await b.event(e)
    await b.event(delegation(1))
    await b.current
    assert len(b.history) == 1 and not b.record
    assert "What time?" in b.send.await_args.args[0]["content"]


async def test_timeout():
    b = controller()

    async def slow(_):
        await asyncio.sleep(1)

    b.decide = slow
    b.timeout = 0.005
    await turn(b, "book", 1)
    assert b.emit.await_args.args[0]["status"] == "TimeoutError" and not b.record


@pytest.mark.parametrize("reply", ["mm hmm", "yes but later", "no", "actually wait"])
async def test_unsafe_confirmation(reply):
    b = controller(decide(), decide("confirm"))
    await turn(b, "book", 1)
    await b.event(fragment("Confirm?", "output", 310))
    await turn(b, reply, 2)
    assert not b.record


async def test_cancel_resistant_backend_and_backchannel():
    started = asyncio.Event()

    async def stubborn(data):
        if data["revision"] == 1:
            started.set()
            try:
                await asyncio.sleep(2)
            except asyncio.CancelledError:
                return decide(name="Stale")
        return decide()

    b = Booking("s", stubborn, AsyncMock(), AsyncMock(), delay=0)
    await b.event(fragment("Alex"))
    await b.event(delegation(1))
    await started.wait()
    await b.event(fragment("mm-hmm", t=110))
    assert b.revision == 1
    await b.event(fragment("Wait, Sam", t=220))
    await asyncio.wait(b.tasks)
    assert b.send.await_count == 1 and b.draft["name"] == "Sam"


async def test_year_conflict_from_live_speech():
    from app.services.transcript import passages, stated_year

    raw = [fragment("January fifteenth, twenty"), fragment(" thirty at two pm", t=200)]
    assert passages(raw)[0]["delta"] == "January fifteenth, twenty thirty at two pm"
    assert stated_year(raw) == 2030
    b = controller(decide().model_copy(update={"date": "2027-01-15"}))
    await b.event(raw[0])
    await b.event(raw[1])
    await b.event(delegation(1))
    await b.current
    assert b.review is None and b.draft["date"] is None and b.record is None
    assert stated_year(raw + [fragment(" actually 2031", t=550)]) == 2031


async def test_correction_without_new_live_delegation():
    b = controller(decide(), decide().model_copy(update={"time": "16:00"}))
    await turn(b, "plumbing at 2 pm", 1)
    await b.event(fragment("Wait", t=500))
    await b.event(fragment(" change it to 4 pm", t=800))
    await asyncio.sleep(1)
    assert b.draft["time"] == "16:00" and b.decide.await_count == 2
    assert b.send.await_args.args[0]["delegation_id"] == "1"
    assert b.record is None
    await b.event(fragment("mm-hmm", t=1000))
    assert b.followup is None
    await b.stop()


async def test_natural_confirmation_and_repeat():
    b = controller(decide(), decide("confirm"))
    await turn(b, "Sam plumbing January 2nd 2099 at two pm", 1)
    await b.event(fragment("Sam, plumbing January 2 at 2pm. Confirm?", "output", 300))
    await b.event(fragment("Yeah, it", t=500))
    await b.event(fragment(" looks good.", t=700))
    await b.event(delegation(2))
    await b.current
    ref = b.record["reference"]
    await turn(b, "I already said confirm it", 4)
    assert b.record["reference"] == ref and b.decide.await_count == 2


async def test_unverified_approval_stays_pending_and_can_retry():
    b = controller(decide(), decide(), decide("confirm"))
    await turn(b, "Sam plumbing", 1)
    await b.event(fragment("Sam, plumbing January 2 at 2pm. Confirm?", "output", 300))
    await turn(b, "Confirm it", 2)
    assert not b.record
    assert "Do not ask for confirmation" in b.send.await_args.args[0]["content"]
    result = b.emit.await_args.args[0]
    assert result["agent_action"] == "review" and result["approval_matched"] is True
    await b.event(fragment("The request was not saved.", "output", 500))
    await turn(b, "I already said confirm it", 3)
    assert b.record["reference"]


async def test_approval_before_recap_or_changed_fields_cannot_commit():
    b = controller(decide(), decide("confirm"), decide("confirm", name="Alex"))
    await turn(b, "Sam plumbing", 1)
    await turn(b, "Confirm it", 2)
    assert not b.record
    await b.event(fragment("Sam, plumbing January 2 at 2pm. Confirm?", "output", 500))
    await turn(b, "Confirm it", 3)
    assert not b.record and b.draft["name"] == "Alex"


async def test_unrelated_question_does_not_restart_booking():
    b = controller(decide())
    await turn(b, "Sam plumbing", 1)
    await b.event(fragment("Do you know about Python?", t=500))
    await asyncio.sleep(1)
    assert b.decide.await_count == 1 and b.draft["name"] == "Sam"
    assert not b.record
    await b.stop()


async def test_name_amendment_keeps_reference_and_requires_fresh_consent():
    b = controller(
        decide(), decide("confirm"), decide("confirm", "Shah Raza"), decide("confirm", "Shah Raza")
    )
    await turn(b, "Sam plumbing", 1)
    await b.event(fragment("Sam, plumbing January 2 at 2pm. Confirm?", "output", 300))
    await turn(b, "Yes", 2)
    original = b.record.copy()
    await turn(b, "My name is Shah Raza", 3)
    result = b.emit.await_args.args[0]
    assert b.record == original == result["booking"]
    assert result["pending_change"]["name"] == "Shah Raza"
    assert not b.decide.await_args.args[0]["awaiting_confirmation"]
    await b.event(fragment("Shah Raza, plumbing January 2 at 2pm. Update?", "output", 700))
    await turn(b, "Confirm it", 4)
    assert b.record == {**original, "name": "Shah Raza"}
    assert "updated" in b.send.await_args.args[0]["content"]
    assert b.emit.await_args.args[0]["pending_change"] is None
    await turn(b, "Yes", 5)
    assert b.decide.await_count == 4


@pytest.mark.parametrize(
    "time,expected", [("25:01", "2:30 PM"), ("24:00", "midnight"), ("12:61", "14:30")]
)
async def test_invalid_clock_time(time, expected):
    b = controller(decide().model_copy(update={"time": time}))
    await turn(b, time, 1)
    assert not b.record and b.review is None
    assert b.draft["time"] is None and b.draft["service"] == "Plumbing"
    assert expected in b.send.await_args.args[0]["content"]


@pytest.mark.parametrize(
    "first,second",
    [
        ("Yes, confirm it", ". Yes, confirm it"),
        ("Yeah, sure, sub", "mit it"),
        ("h-", "Yeah, submit it"),
        ("Yes, go ahead and", " confirm it"),
    ],
)
async def test_natural_approval_after_two_corrections(first, second):
    original = Decision(
        action="review",
        name="Sam",
        service="AC Repair",
        date="2099-01-02",
        time="15:00",
        question=None,
    )
    revised = original.model_copy(update={"name": "Alex", "time": "17:00"})
    b = controller(original, revised, revised.model_copy(update={"action": "confirm"}))
    await turn(b, "Sam, AC repair January 2nd 2099 at three pm", 1)
    await b.event(fragment("Sam, AC repair January 2 at 3pm. Should I", "output", 300))
    await turn(b, "Change the time to 5pm and my name to Alex", 2)
    await b.event(fragment("Alex, AC repair January 2 at 5pm. Should I book", "output", 500))
    await b.event(fragment(first, t=600))
    await b.event(fragment(second, t=800))
    await b.event(delegation(3))
    await b.current
    assert b.record["name"] == "Alex" and b.record["time"] == "17:00"
    result = b.emit.await_args.args[0]
    assert result["agent_action"] == "confirm" and result["approval_matched"] is True
    reference = b.record["reference"]
    await turn(b, "Yeah", 5)
    assert b.record["reference"] == reference and b.decide.await_count == 3


async def test_unverified_draft_gets_only_one_confirmation_followup():
    b = controller(decide(), decide(), decide(), decide("review", "Alex"), decide("review", "Alex"))
    await turn(b, "Sam plumbing", 1)
    await b.event(fragment("Sam, plumbing January 2 at 2pm. Confirm?", "output", 300))
    await turn(b, "I think so", 2)
    assert "Ask briefly" in b.send.await_args.args[0]["content"]
    await b.event(fragment("Should I book those same details?", "output", 500))
    await turn(b, "Yeah", 3)
    assert "Do not ask for confirmation" in b.send.await_args.args[0]["content"]
    assert b.record is None
    await turn(b, "Change the name to Alex", 4)
    await b.event(fragment("Alex, plumbing January 2 at 2pm. Confirm?", "output", 900))
    await turn(b, "I think so", 5)
    assert "Ask briefly" in b.send.await_args.args[0]["content"]
    assert b.record is None


async def test_submit_request_without_native_delegation():
    b = controller(decide(), decide("confirm"))
    await turn(b, "Sam, plumbing January 2 at 2pm", 1)
    await b.event(fragment("Sam, plumbing January 2 at 2pm. Shall I submit it?", "output", 300))
    await b.event(fragment("h-Yeah, submit it", t=500))
    await asyncio.sleep(1)
    assert b.record and b.record["reference"]
    await b.stop()
