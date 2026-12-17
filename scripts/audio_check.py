"""Offline measurement of channel energy on scripted recordings only."""

import array
import json
import math
import statistics
import subprocess
import sys
from pathlib import Path


def bounds(samples):
    windows = [
        i // 160
        for i in range(0, len(samples) - 159, 160)
        if sum(v * v for v in samples[i : i + 160]) / 160 > (32768 * 0.012) ** 2
    ]
    if not windows:
        raise ValueError("Empty channel")
    return windows[0] * 10, (windows[-1] + 1) * 10


def inspect(path):
    pcm = array.array(
        "h",
        subprocess.check_output(
            ["ffmpeg", "-loglevel", "error", "-i", str(path), "-ar", "16000", "-f", "s16le", "-"]
        ),
    )
    caller = bounds(pcm[::2])
    peer = bounds(pcm[1::2])
    return {
        "file": path.name,
        "caller": caller,
        "peer": peer,
        "gap_ms": peer[0] - caller[1] if path.stem != "interrupt" else None,
    }


if __name__ == "__main__":
    rows = [inspect(Path(f)) for f in sys.argv[1:]]
    gaps = sorted(r["gap_ms"] for r in rows if r["gap_ms"] is not None)
    print(
        json.dumps(
            {
                "n": len(gaps),
                "median": statistics.median(gaps),
                "p95": gaps[math.ceil(0.95 * len(gaps)) - 1],
                "rows": rows,
            },
            indent=2,
        )
    )
