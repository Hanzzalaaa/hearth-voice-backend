"""One billable WebRTC handshake and client delegation, no external actions."""

import asyncio
import json
import time
from pathlib import Path

import httpx

from app.core.config import missing
from app.integrations import live


async def probe():
    if "OPENAI_API_KEY" in missing():
        raise SystemExit("Missing key")
    peer = Path(__file__).resolve().parents[2] / "frontend/scripts/live-peer.mjs"
    proc = await asyncio.create_subprocess_exec(
        "node", str(peer), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
    )
    try:
        offer = json.loads(await asyncio.wait_for(proc.stdout.readline(), 15))
        async with httpx.AsyncClient(timeout=15) as client:
            started = time.perf_counter()
            session, answer = await live.create(client, offer["sdp"])
            print(
                "Live session created in",
                round((time.perf_counter() - started) * 1000),
                "ms",
                flush=True,
            )
            async with live.attach(session) as side:
                print("Sideband attached", flush=True)
                proc.stdin.write((json.dumps({"sdp": answer}) + "\n").encode())
                await proc.stdin.drain()
                seen = set()
                try:
                    async with asyncio.timeout(18):
                        async for raw in side:
                            event = json.loads(raw)
                            kind = event["type"]
                            if kind not in seen:
                                print(kind, flush=True)
                            seen.add(kind)
                            if (
                                kind == "session.delegation.created"
                                and event["delegation"]["target"] == "client"
                                and "session.input_transcript.delta" in seen
                            ):
                                print("Client delegation and transcript received")
                                break
                            if kind in ("error", "session.closed"):
                                raise RuntimeError(kind)
                finally:
                    await side.send(json.dumps({"type": "session.close"}))
                    async with asyncio.timeout(4):
                        async for raw in side:
                            if json.loads(raw)["type"] == "session.closed":
                                print("session.closed")
                                break
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 4)
        except TimeoutError:
            proc.kill()
            await proc.wait()


if __name__ == "__main__":
    try:
        asyncio.run(probe())
    except httpx.HTTPStatusError as exc:
        error = exc.response.json().get("error", {})
        raise SystemExit(
            f"Live HTTP {exc.response.status_code} {error.get('code')} {error.get('param')}"
        )
