"""Offline replay of a complete recap followed by a single caller response."""

import json
from app.schemas.booking import Decision
from app.services.booking import Booking
from scripts.benchmark import fragment

APPROVALS = (
    "Yeah, it looks good",
    "Confirm it",
    "I already said confirm it",
    "Yes",
    "Yes, I confirm",
    "Please book it",
    "That sounds good",
    "Go ahead and book it",
    "Yes, that's correct",
    "Confirm it please",
)
UNSAFE = (
    "No",
    "Don't confirm it",
    "Yes, but change the time",
    "Cancel it",
    "Mm-hmm",
    "Maybe",
    "I didn't say confirm it",
    "Can I confirm it later?",
    "Confirm it?",
    "Yes, wait",
    "I said don't confirm it",
    "Is that confirmed?",
)


def replay(reply):
    fields = dict(name="Sam", service="AC Repair", date="2099-01-02", time="19:00")
    booking = Booking("offline", None, None, None)
    history = [fragment("Sam, AC repair January second 2099 at seven PM")]
    booking.apply(Decision(**fields, action="review", question=None), history)
    history.extend(
        [
            fragment("Sam, AC repair on January second 2099 at seven PM. Confirm?", "output", 500),
            fragment(reply, t=1000),
        ]
    )
    # Deliberately supply confirm even on unsafe cases to isolate the local safety check.
    message = booking.apply(Decision(**fields, action="confirm", question=None), history)
    return {
        "reply": reply,
        "booked": bool(booking.record),
        "repeated_recap": "Read back every field" in message,
    }


if __name__ == "__main__":
    positives = list(map(replay, APPROVALS))
    negatives = list(map(replay, UNSAFE))
    print(
        json.dumps(
            dict(
                approved=sum(r["booked"] for r in positives),
                repeated=sum(r["repeated_recap"] for r in positives),
                false_confirmations=sum(r["booked"] for r in negatives),
                approvals=positives,
                unsafe=negatives,
            ),
            indent=2,
        )
    )
