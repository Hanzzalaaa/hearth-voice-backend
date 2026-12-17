import asyncio
import json
import statistics
import time

from app.schemas.booking import Decision
from app.services.booking import Booking


def fragment(text, role="input", t=0):
    return {
        "type": f"session.{role}_transcript.delta",
        "delta": text,
        "start_ms": t,
        "end_ms": t + 100,
    }


def delegation(i):
    return {
        "type": "session.delegation.created",
        "delegation": {"target": "client", "id": str(i)},
        "offset_ms": 100,
    }


async def trial():
    sent = []
    started = asyncio.Event()

    async def decide(data):
        old = len(data["transcript"]) == 1
        started.set()
        await asyncio.sleep(0.06 if old else 0.01)
        return Decision(
            action="ask",
            name="Alex" if old else "Sam",
            service=None,
            date=None,
            time=None,
            question="Which service?",
        )

    async def emit(e):
        pass

    async def send(e):
        sent.append(e["delegation_id"])

    b = Booking("fixture", decide, emit, send, delay=0)
    await b.event(fragment("Alex"))
    await b.event(delegation(1))
    await started.wait()
    start = time.perf_counter()
    await b.event(fragment(" actually Sam", t=200))
    await b.event(delegation(2))
    await asyncio.wait(b.tasks)
    return {
        "ms": round(1000 * (time.perf_counter() - start), 3),
        "sent": sent,
        "name": b.draft["name"],
    }


async def main():
    runs = [await trial() for _ in range(30)]
    times = sorted(r["ms"] for r in runs)
    print(
        json.dumps(
            {
                "n": len(runs),
                "median": statistics.median(times),
                "p95": times[28],
                "stale": sum("1" in r["sent"] for r in runs),
                "correct": sum(r["name"] == "Sam" for r in runs),
                "runs": runs,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
