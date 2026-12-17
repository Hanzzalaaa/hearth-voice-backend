"""Aggregate diagnostics paired with reviewer annotations on the recording clock."""

import json
import math
import statistics
import sys
from pathlib import Path


def stats(values):
    if not values:
        return {"n": 0, "median_ms": None, "p95_ms": None}
    return {
        "n": len(values),
        "median_ms": statistics.median(values),
        "p95_ms": sorted(values)[math.ceil(0.95 * len(values)) - 1],
    }


def report(files):
    samples = {
        k: [] for k in ("connection", "mcp", "first_audible", "first_useful", "interruption_stop")
    }
    completed = accurate = expected = 0
    for filename in files:
        path = Path(filename)
        review = json.loads(path.read_text())
        events = json.loads((path.parent / review["diagnostics"]).read_text())
        booking = {}
        for e in events:
            if e["type"] == "connected":
                samples["connection"].append(e["at"])
            if e["type"] == "result":
                booking = e["booking"]
                if e["status"] == "ready" and e.get("duration_ms") is not None:
                    samples["mcp"].append(e["duration_ms"])
        for metric, start, end in [
            ("first_audible", "request_end", "audible"),
            ("first_useful", "request_end", "useful"),
            ("interruption_stop", "interrupt", "stopped"),
        ]:
            if review.get(start) is not None and review.get(end) is not None:
                samples[metric].append(review[end] - review[start])
        if review.get("expected"):
            expected += 1
            if booking.get("reference"):
                accurate += int(all(booking.get(k) == v for k, v in review["expected"].items()))
                completed += 1
    return {
        **{k: stats(v) for k, v in samples.items()},
        "booking_attempts": expected,
        "completion": completed / expected if expected else None,
        "accuracy_among_completed": accurate / completed if completed else None,
    }


if __name__ == "__main__":
    print(json.dumps(report(sys.argv[1:]), indent=2))
