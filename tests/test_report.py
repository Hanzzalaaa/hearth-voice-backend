import json

from scripts.report import report


def test_independent_clocks(tmp_path):
    (tmp_path / "events.json").write_text(
        json.dumps(
            [
                {"type": "connected", "at": 999},
                {
                    "type": "result",
                    "duration_ms": 300,
                    "status": "ready",
                    "booking": {"name": "Alex", "reference": "x"},
                },
            ]
        )
    )
    path = tmp_path / "review.json"
    path.write_text(
        json.dumps(
            {
                "diagnostics": "events.json",
                "expected": {"name": "Sam"},
                "request_end": 4200,
                "audible": 4300,
                "useful": 4600,
                "interrupt": 4900,
                "stopped": 5070,
            }
        )
    )
    r = report([path])
    assert r["first_audible"]["median_ms"] == 100 and r["first_useful"]["median_ms"] == 400
    assert r["interruption_stop"]["p95_ms"] == 170
    assert r["completion"] == 1 and r["accuracy_among_completed"] == 0
