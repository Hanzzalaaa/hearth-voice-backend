import asyncio
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.schemas.booking import Decision
from app.services.scope import REDIRECT, ScopeGuard
from app.services.transcript import approval_only, approves_recap, stated_year


def now():
    return datetime.now(ZoneInfo(os.getenv("BOOKING_TZ", "Asia/Karachi")))


def words(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


class Booking:
    def __init__(
        self,
        session: str,
        decide: Callable[[dict], Awaitable[Decision]],
        emit: Callable[[dict], Awaitable[None]],
        send: Callable[[dict], Awaitable[None]],
        delay: float = 0.18,
        timeout: float = 9,
    ):
        self.session, self.decide, self.emit, self.send = session, decide, emit, send
        self.delay, self.timeout = delay, timeout
        self.history = []
        self.scope = ScopeGuard()
        self.seen = set()
        self.ids = set()
        self.revision = 0
        self.active = None
        self.last_task = None
        self.followup = None
        self.followup_start = 0
        self.tasks = set()
        self.draft = {}
        self.record = None
        self.committed_at = 0
        self.review = None
        self.reprompted = False
        self.closed = False

    async def event(self, e: dict) -> None:
        if self.closed:
            return
        key = e.get("event_id")
        if key and key in self.seen:
            return
        if key:
            self.seen.add(key)
        kind = e["type"]
        if kind in ("session.input_transcript.delta", "session.output_transcript.delta"):
            self.history.append(e)
            redirect = self.scope.observe(e)
            if self.scope.blocked:
                self.followup_start = len(self.history)
                if redirect:
                    await self.redirect()
                await self.emit(e)
                return
            if "input_transcript" in kind and words(e["delta"]) not in {
                "",
                "mm",
                "mm hmm",
                "mhm",
                "uh huh",
            }:
                if self.active:
                    self.schedule(*self.active)
                elif self.last_task:
                    # Native yielding may acknowledge a correction without emitting
                    # another delegation. Continue the existing task after a grace
                    # period. A native delegation always takes precedence.
                    if self.followup:
                        self.followup.cancel()
                    self.followup = asyncio.get_running_loop().call_later(
                        0.85, self.resume_correction
                    )
            await self.emit(e)
        elif kind == "session.delegation.created":
            d = e["delegation"]
            if d["target"] != "client" or d["id"] in self.ids:
                return
            self.ids.add(d["id"])
            if self.scope.blocked:
                return
            self.schedule(d["id"], e["offset_ms"])

    async def redirect(self):
        # A late decision must not change a pending draft during a detour.
        if self.followup:
            self.followup.cancel()
            self.followup = None
        if self.active:
            self.revision += 1
            self.current.cancel()
            self.active = None
        await self.send(
            {
                "type": "session.instructions.append",
                "event_id": uuid4().hex,
                "delegation_id": None,
                "content": REDIRECT,
            }
        )
        await self.emit(
            dict(
                type="result",
                status="out_of_scope",
                booking=self.record or self.draft,
                pending_change=self.draft if self.record and self.review is not None else None,
            )
        )

    def resume_correction(self):
        # Native delegation handles ordinary replies. Do not send every side
        # conversation to Luna just because an earlier booking task exists.
        self.followup = None
        recent = self.history[self.followup_start :]
        self.followup_start = len(self.history)
        reply = "".join(e["delta"] for e in recent if "input_transcript" in e["type"])
        if (self.review is not None and approval_only(reply)) or re.search(
            r"\b(?:change|correct|update|switch|move|reschedule|instead|make it|my name is)\b",
            words(reply),
        ):
            self.schedule(*self.last_task)

    def schedule(self, did: str, offset: int) -> None:
        if self.closed:
            return
        if self.followup:
            self.followup.cancel()
            self.followup = None
        if self.active:
            self.current.cancel()
        self.revision += 1
        self.active = self.last_task = (did, offset)
        task = asyncio.create_task(self.run(did, offset, self.revision))
        self.tasks.add(task)
        self.current = task
        task.add_done_callback(self.tasks.discard)

    async def stop(self):
        self.closed = True
        if self.followup:
            self.followup.cancel()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def run(self, did, offset, rev):
        meta = {
            "session": self.session,
            "delegation": did,
            "operation": uuid4().hex,
            "revision": rev,
            "offset_ms": offset,
        }
        await self.emit(dict(type="working", **meta))
        await asyncio.sleep(self.delay)
        start = time.perf_counter()
        snapshot = self.history.copy()
        called = False
        status = "ready"
        try:
            since_commit = "".join(
                e["delta"] for e in snapshot[self.committed_at :] if "input_transcript" in e["type"]
            )
            if (
                self.record
                and self.review is None
                and (not since_commit.strip() or approval_only(since_commit))
            ):
                message = "Already confirmed. The existing reference is " + self.record["reference"]
            elif not any("input_transcript" in e["type"] for e in snapshot):
                message = "Please ask the caller to repeat the request."
            else:
                payload = dict(
                    **meta,
                    now=now().isoformat(),
                    draft=self.draft,
                    existing_booking=(
                        {k: v for k, v in self.record.items() if k != "reference"}
                        if self.record
                        else None
                    ),
                    explicit_caller_year=stated_year(snapshot),
                    awaiting_confirmation=self.review is not None,
                    transcript=sorted(snapshot, key=lambda e: e["start_ms"])[-240:],
                )
                called = True
                start = time.perf_counter()
                async with asyncio.timeout(self.timeout):
                    decision = await self.decide(payload)
                if rev != self.revision or self.closed:
                    return
                meta["agent_action"] = decision.action
                if self.review is not None:
                    meta["approval_matched"] = approves_recap(snapshot[self.review :])
                message = self.apply(decision, snapshot)
        except Exception as exc:
            status = type(exc).__name__
            message = (
                "Unable to verify that request. Do not claim success. Ask the caller to try again."
            )
        if rev != self.revision or self.closed:
            return
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        self.active = None
        self.followup_start = len(snapshot)
        result = dict(
            **meta,
            type="result",
            status=status,
            duration_ms=elapsed if called else None,
            booking=self.record or self.draft,
            pending_change=self.draft if self.record and self.review is not None else None,
        )
        logging.getLogger("uvicorn.error").info(
            json.dumps({k: v for k, v in result.items() if k not in {"booking", "pending_change"}})
        )
        await self.send(
            {
                "type": "session.commentary.append",
                "delegation_id": did,
                "event_id": meta["operation"],
                "content": message,
            }
        )
        await self.emit(result)

    def apply(self, d: Decision, snapshot: list[dict]) -> str:
        fields = d.model_dump(exclude={"question", "action"})
        unchanged = "Existing booking unchanged. " if self.record else "No booking yet. "
        if d.time and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", d.time):
            self.review = None
            self.draft = {**fields, "time": None}
            if d.time == "24:00":
                return unchanged + "Ask which date the caller means for midnight."
            return (
                unchanged
                + "Explain that hours run from 00 to 23 and minutes from 00 to 59. Ask for a time like 2:30 PM or 14:30."
            )
        year = stated_year(snapshot)
        if year and d.date and int(d.date[:4]) != year:
            self.review = None
            self.draft = {**fields, "date": None}
            return (
                unchanged
                + "The proposed year conflicts with the caller. Ask for the full date including year."
            )
        if d.action == "ask":
            if not d.question or not d.question.endswith("?"):
                raise ValueError()
            self.review = None
            self.draft = fields
            return unchanged + "Ask only this clarification: " + json.dumps(d.question)
        if not all(fields.values()):
            raise ValueError()
        when = datetime.strptime(f"{d.date} {d.time}", "%Y-%m-%d %H:%M")
        if when <= now().replace(tzinfo=None):
            raise ValueError()
        if self.record and all(self.record[k] == v for k, v in fields.items()):
            self.review = None
            self.draft = fields
            return unchanged + "If a detail needs correcting, ask which detail and its new value."
        summary = json.dumps(fields, ensure_ascii=False)
        if self.review is not None and self.draft == fields:
            approved = approves_recap(snapshot[self.review :])
            if d.action == "confirm" and approved:
                action = "updated" if self.record else "created"
                reference = self.record["reference"] if self.record else uuid4().hex[:10]
                self.record = {**fields, "reference": reference}
                self.committed_at = len(snapshot)
                self.review = None
                return f"Verified simulated booking {action}. Read back these data: " + json.dumps(
                    self.record
                )
            # A new reply must stand on its own. Do not replay unchanged fields.
            self.review = len(snapshot)
            if approved or self.reprompted:
                self.reprompted = True
                return (
                    unchanged + "Verification is still pending. Do not ask for confirmation "
                    "again. Do not repeat the details. Say the request was not saved "
                    "and wait for the caller."
                )
            self.reprompted = True
            return (
                "Still pending. Do not repeat the recap. Ask briefly whether to book "
                "those same details. If the caller declined, do not press for approval."
            )
        self.draft = fields
        self.review = len(snapshot)
        self.reprompted = False
        if self.record:
            return (
                unchanged
                + "Read back the proposed details and ask whether to update this same booking: "
                + summary
            )
        return (
            "Still pending. Read back every field and ask whether to book these details: " + summary
        )
