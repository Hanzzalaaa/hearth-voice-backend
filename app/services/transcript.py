"""Prepare readable speech for Luna and flag explicit year conflicts."""

import re
from calendar import month_name

from app.services.scope import unrelated


def passages(events: list[dict]) -> list[dict]:
    rows = []
    for e in sorted(events, key=lambda e: e["start_ms"]):
        if rows and rows[-1]["type"] == e["type"] and e["start_ms"] - rows[-1]["end_ms"] < 1600:
            rows[-1]["delta"] += e["delta"]
            rows[-1]["end_ms"] = e["end_ms"]
        else:
            rows.append({key: e[key] for key in ("type", "start_ms", "end_ms", "delta")})
    return rows


# Only validate explicit year mentions. Luna still resolves the requested date.
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
UNITS = "one two three four five six seven eight nine".split()
MONTHS = "|".join(month_name[1:])
SPOKEN = re.compile(
    rf"\b(?:{MONTHS})\b.{{0,32}}?\b(?:twenty|two thousand(?: and)?) ({'|'.join(TENS)})(?:[ -]({'|'.join(UNITS)}))?\b",
    re.I,
)


def stated_year(events: list[dict]) -> int | None:
    year = None
    for row in passages(events):
        if row["type"] != "session.input_transcript.delta":
            continue
        text = row["delta"].lower()
        mentions = [(m.start(), int(m[0])) for m in re.finditer(r"\b20\d\d\b", text)]
        for m in SPOKEN.finditer(text):
            ones = 1 + UNITS.index(m[2]) if m[2] else 0
            mentions.append((m.start(1), 2020 + 10 * TENS.index(m[1]) + ones))
        if mentions:
            year = max(mentions)[1]
    return year


# A second check on Luna's confirm decision. Match the entire reply so a
# correction, negation or condition cannot hide behind a positive prefix.
# Polite lead-ins only count with a complete instruction. Match every word,
# including anything after the instruction, so "submit it, but wait" fails.
BOOKING_INSTRUCTION = re.compile(
    r"(?:(?:yes|yeah|yep|ok|okay) )?(?:sure )?(?:please )?"
    r"(?:go ahead (?:and )?)?(?:confirm|submit|book|approve) "
    r"(?:it|that|(?:this|the|my) (?:booking|appointment|visit|request))"
    r"(?: please)?"
)
APPROVAL = re.compile(
    r"(?:please )?"
    r"(?:(?:yes|yeah|yep)(?: you can)?|"
    r"(?:(?:yes|yeah|yep) )?(?:"
    r"(?:it |that )?(?:looks|sounds) good(?: to me)?|"
    r"that(?: s| is) (?:right|correct)|"
    r"(?:i (?:already )?said )?(?:i )?confirm(?: it| the booking)?|"
    r"go ahead"
    r"))(?: please)?"
)


def approval_only(text: str) -> bool:
    # A false start can be transcribed as "h-Yeah". Never strip whole words.
    text = re.sub(r"^\s*[hy][-—]\s*(?=y(?:es|eah|ep)\b)", "", text.casefold())
    normalized = re.sub(r"[\s.,!‘’'—-]+", " ", text).strip()
    # Collapse only leading repetitions. Preserve conditions, questions and negations.
    normalized = re.sub(r"^(?:yes|yeah|yep)(?: (?:yes|yeah|yep))+\b", "yes", normalized)
    # A caller can repeat a complete answer while interrupting the recap.
    # Only collapse identical phrases, then validate the entire remaining text.
    repeated = re.fullmatch(r"(.{1,64}?)(?: \1)+", normalized)
    if repeated:
        normalized = repeated[1]
    return bool(APPROVAL.fullmatch(normalized) or BOOKING_INSTRUCTION.fullmatch(normalized))


def approves_recap(events: list[dict]) -> bool:
    """Require a fresh response to assistant speech after the latest review."""
    rows = passages(events)
    # A fresh, explicit booking question separates the answer from earlier
    # unrelated speech. A backchannel alone cannot erase a caller's objection.
    for i in range(len(rows) - 1, -1, -1):
        row = rows[i]
        if row["type"] == "session.output_transcript.delta" and re.search(
            r"\b(?:book|booking|confirm|submit|update|correct|right)\b[^?]*\?", row["delta"], re.I
        ):
            rows = rows[i:]
            break
    inputs = [
        r for r in rows if r["type"] == "session.input_transcript.delta" and r["delta"].strip()
    ]
    if not inputs or not any(
        r["type"] == "session.output_transcript.delta"
        and r["start_ms"] < inputs[0]["start_ms"]
        and r["delta"].strip()
        for r in rows
    ):
        return False
    reply = " ".join(r["delta"] for r in inputs)
    if approval_only(reply):
        return True
    # After a detour, require a new explicit booking command following the
    # assistant's response. A bare "yes" may be about the unrelated subject.
    prior = " ".join(r["delta"] for r in inputs[:-1])
    if not unrelated(prior) or not re.search(
        r"\b(?:book|booking|confirm|submit|update)\b[^?]*\?", rows[0]["delta"], re.I
    ):
        return False
    if re.search(
        r"\b(?:no|not|don['’ ]?t|never|wait|stop|cancel|change|move|instead|unless|if|but|later)\b",
        prior,
        re.I,
    ):
        return False
    latest = inputs[-1]
    return (
        any(
            r["type"] == "session.output_transcript.delta"
            and re.search(r"\b(?:hearth|help|services|pending|coding)\b", r["delta"], re.I)
            and inputs[-2]["end_ms"] <= r["start_ms"] < latest["start_ms"]
            for r in rows
        )
        and bool(re.search(r"\b(?:confirm|submit|book|approve)\b", latest["delta"], re.I))
        and approval_only(latest["delta"])
    )


END_CALL = re.compile(
    r"(?:(?:ok|okay|thanks|thank you) )?"
    r"(?:(?:bye|goodbye)(?: bye)*|"
    r"(?:(?:can|could|would) you )?(?:please )?"
    r"(?:(?:end|disconnect|close|cut off|stop) (?:this |the |our )?(?:call|conversation)|hang up)"
    r"(?: now| please)?)"
)


def requests_hangup(events: list[dict]) -> bool:
    """Match an entire caller utterance, never the assistant's farewell."""
    caller = [e for e in passages(events) if e["type"] == "session.input_transcript.delta"]
    if not caller:
        return False
    text = caller[-1]["delta"]
    normalized = re.sub(r"[\s.,!?—-]+", " ", text.casefold()).strip()
    return END_CALL.fullmatch(normalized) is not None
