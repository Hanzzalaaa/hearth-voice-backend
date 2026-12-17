"""Early, local redirects for recognizable requests outside Hearth's scope."""

import re

# Match requests, not isolated names or ambiguous terms like "code" or "function".
UNRELATED = re.compile(
    r"\b(?:"
    r"(?:write|define|create|implement|declare) (?:me )?(?:a |an |the )?"
    r"(?:(?:py|python|javascript|java|typescript|sql) )?(?:function|script|program|algorithm|query)"
    r"|(?:write|generate|debug) (?:some |a |my |the )?(?:python |javascript )?code"
    r"|(?:know|teach me|tell me|what is|explain|functions? in|code in) (?:about )?"
    r"(?:python|javascript|typescript|programming)"
    r"|(?:how many|how much) calories"
    r"|(?:what s|what is|tell me|name) (?:the )?capital (?:city )?of"
    r"|(?:tell me|write|sing) (?:a |me a )?(?:joke|poem|song)"
    r")\b"
)

REDIRECT = (
    "For the current unrelated question only, stop any off-topic explanation. "
    "Let the caller finish. Say only: 'I can only help with Hearth home services.' "
    "Do not answer the question, offer a booking or ask for confirmation. "
    "Leave any booking unchanged. Resume normal service on the next relevant request."
)


def unrelated(text: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return bool(UNRELATED.search(normalized))


class ScopeGuard:
    """Accumulate streamed words and redirect at most once per caller turn."""

    def __init__(self):
        self.blocked = False
        self.text = ""
        self.answer = ""
        self.end_ms = 0

    def observe(self, event: dict) -> bool:
        if event["type"] == "session.output_transcript.delta":
            self.answer = (self.answer + event["delta"])[-128:]
            return False
        # Brief listening sounds can arrive between fragments of the question.
        spoken = re.sub(r"[^a-z]+", " ", self.answer.lower()).strip()
        if event["start_ms"] - self.end_ms >= 1600 or spoken not in {
            "",
            "mm",
            "mhm",
            "mm hmm",
            "uh huh",
            "hmm",
        }:
            self.text = ""
            self.blocked = False
        self.answer = ""
        self.end_ms = event["end_ms"]
        self.text = (self.text + event["delta"])[-512:]
        if self.blocked or not unrelated(self.text):
            return False
        self.blocked = True
        return True
