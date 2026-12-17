import asyncio
from unittest.mock import AsyncMock

import pytest

from app.schemas.booking import Decision
from app.services.booking import Booking
from app.services.scope import unrelated
from app.services.transcript import approves_recap
from scripts.benchmark import delegation, fragment


@pytest.mark.parametrize(
    "question",
    [
        "Do you know about Python?",
        "How do I write a py- function in Python?",
        "Show me how to define a JavaScript function",
        "Can you quickly explain Python?",
        "How many calories are in mayonnaise?",
        "What is the capital of the US?",
        "Tell me a joke",
    ],
)
def test_recognizes_unrelated_requests(question):
    assert unrelated(question)


@pytest.mark.parametrize(
    "question",
    [
        "My AC shows error code E5.",
        "Can you explain the code on my AC?",
        "Explain the function of an AC filter.",
        "My name is Python. Book plumbing at 2 pm.",
        "Can you tell me about electrical maintenance?",
        "Can you also repair a car?",
        "What does an AC repair cost?",
        "Yes, but change it to 6 PM.",
    ],
)
def test_does_not_interfere_with_booking_or_service_questions(question):
    assert not unrelated(question)


def decision(action):
    return Decision(
        action=action,
        service="AC Repair",
        name="Alex",
        date="2099-01-02",
        time="17:00",
        question=None,
    )


async def test_split_question_during_confirmation_redirects_once_then_allows_explicit_booking():
    decide = AsyncMock(side_effect=[decision("review"), decision("confirm")])
    send = AsyncMock()
    b = Booking("fixture", decide, AsyncMock(), send, delay=0)
    await b.event(fragment("AC repair for Alex tomorrow at five"))
    await b.event(delegation(1))
    await b.current
    draft = b.draft.copy()
    send.reset_mock()
    await b.event(fragment("Alex, AC repair tomorrow at 5. Shall I book it?", "output", 200))
    await b.event(fragment("Mm", t=400))
    await b.event(fragment(" Yeah. O-okay, before I confirm, can you quickly tell me", t=600))
    await b.event(fragment(" how to write a py-", t=800))
    await b.event(fragment(" function", t=1000))
    await b.event(fragment(" in Python", t=1200))
    await b.event(delegation(2))
    assert b.draft == draft and b.record is None and b.review is not None
    assert b.followup is None and decide.await_count == 1
    send.assert_awaited_once()
    instruction = send.await_args.args[0]
    assert instruction["type"] == "session.instructions.append"
    assert instruction["delegation_id"] is None and instruction["event_id"]
    assert "Python" not in instruction["content"]
    await b.event(fragment("I can only help with home services.", "output", 1400))
    await b.event(fragment("Yes, confirm it", t=1800))
    await b.event(delegation(3))
    await b.current
    assert b.record and b.record["name"] == "Alex" and b.record["time"] == "17:00"
    await b.stop()


async def test_redirect_cancels_inflight_work_even_if_it_returns_late():
    entered = asyncio.Event()

    async def late(payload):
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return decision("review")

    b = Booking("fixture", late, AsyncMock(), AsyncMock(), delay=0)
    await b.event(fragment("Yeah, before I confirm"))
    await b.event(delegation(1))
    await entered.wait()
    await b.event(fragment(" tell me how to write a function", t=300))
    await b.event(fragment(" in Python", t=500))
    await b.current
    assert not b.record and not b.draft
    b.send.assert_awaited_once()
    assert b.send.await_args.args[0]["type"] == "session.instructions.append"
    await b.stop()


@pytest.mark.parametrize(
    "detour,reply",
    [
        ("Before I confirm, tell me about Python", "Yes"),
        ("Don't book it, tell me about Python", "Confirm it"),
        ("Tell me about Python", "Confirm it if it is free"),
        ("Change the date and tell me about Python", "Book it"),
        ("Dont book it, tell me about Python", "Confirm it"),
    ],
)
def test_redirect_never_supplies_consent(detour, reply):
    assert not approves_recap(
        [
            fragment("Should I book it?", "output"),
            fragment(detour, t=200),
            fragment("I can only help with home services.", "output", 500),
            fragment(reply, t=700),
        ]
    )
