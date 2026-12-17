import asyncio
import json
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.config import ORIGIN, missing
from app.integrations import agentplace, live
from app.services.booking import Booking
from app.services.transcript import requests_hangup

router = APIRouter()


@router.get("/health")
def health():
    return {"missing": missing()}


async def bridge(browser, side, session, answer, decide, setup=None):
    async def send(event):
        await side.send(json.dumps(event))

    booking = Booking(session, decide, browser.send_json, send)

    hangup = asyncio.Event()
    pending_close = None

    async def listen():
        nonlocal pending_close
        async for raw in side:
            event = json.loads(raw)
            if event["type"] == "session.closed":
                await browser.send_json({"type": "closed", "usage": event.get("usage")})
                return
            if event["type"] in ("error", "session.error"):
                raise RuntimeError("Live error")
            await booking.event(event)
            if event["type"] == "session.input_transcript.delta" and not booking.closed:
                if pending_close:
                    pending_close.cancel()
                    pending_close = None
                if requests_hangup(booking.history):
                    # Leave room for a trailing "wait" or a corrected transcript.
                    pending_close = asyncio.get_running_loop().call_later(0.9, hangup.set)
        raise ConnectionError("Sideband disconnected")

    await browser.send_json({"type": "answer", "session": session, "sdp": answer, "setup": setup})
    reader = asyncio.create_task(listen())
    end = asyncio.create_task(browser.receive_text())
    spoken_end = asyncio.create_task(hangup.wait())
    try:
        await asyncio.wait(
            [reader, end, spoken_end], return_when=asyncio.FIRST_COMPLETED, timeout=900
        )
        await booking.stop()
        if not reader.done():
            await send({"type": "session.close"})
            await asyncio.wait_for(reader, 3)
        else:
            reader.result()
    finally:
        await booking.stop()
        if pending_close:
            pending_close.cancel()
        spoken_end.cancel()
        reader.cancel()
        end.cancel()
        await asyncio.gather(reader, end, spoken_end, return_exceptions=True)


@router.websocket("/voice")
async def voice(browser: WebSocket):
    if browser.headers.get("origin") != ORIGIN:
        await browser.close(code=1008)
        return
    await browser.accept()
    stage = "configuration"
    try:
        if missing():
            await browser.send_json(
                {
                    "type": "error",
                    "message": "Server setup incomplete. Missing " + ", ".join(missing()),
                }
            )
            return
        offer = await asyncio.wait_for(browser.receive_json(), 10)
        sdp = offer["sdp"]
        if not isinstance(sdp, str) or not 0 < len(sdp) <= 65536:
            raise ValueError()
        stage = "Agentplace MCP"
        async with agentplace.connecting() as agent:
            stage = "GPT-Live session"
            start = time.perf_counter()
            session, answer = await live.create(browser.app.state.http, sdp)
            created = time.perf_counter()
            stage = "Live sideband"
            async with live.attach(session) as side:
                attached = time.perf_counter()
                stage = "Agentplace MCP"
                try:
                    async with asyncio.timeout(8):
                        decide, mcp_ms = await agent
                except (Exception, asyncio.CancelledError):
                    await side.send(json.dumps({"type": "session.close"}))
                    raise
                setup = {
                    "mcp_ms": mcp_ms,
                    "live_ms": round((created - start) * 1000),
                    "sideband_ms": round((attached - created) * 1000),
                }
                stage = "Call"
                await bridge(browser, side, session, answer, decide, setup)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logging.warning(json.dumps({"stage": stage, "error": type(exc).__name__}))
        try:
            await browser.send_json(
                {
                    "type": "error",
                    "message": stage + " failed. Check the server configuration or try again.",
                }
            )
        except (WebSocketDisconnect, RuntimeError):
            pass
    finally:
        try:
            await browser.close()
        except (WebSocketDisconnect, RuntimeError):
            pass
