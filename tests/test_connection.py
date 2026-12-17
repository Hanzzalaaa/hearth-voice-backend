"""No provider traffic. Gates enforce startup ordering without timing assumptions."""

import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from app.api import sessions
from app.integrations import agentplace, live


@pytest.fixture
def browser(monkeypatch):
    monkeypatch.setattr(sessions, "missing", lambda: [])
    monkeypatch.setenv("AGENTPLACE_MCP_URL", "https://example.test/mcp")
    ws = AsyncMock()
    ws.headers = {"origin": sessions.ORIGIN}
    ws.receive_json.return_value = {"sdp": "offer"}
    return ws


async def test_voice_and_mcp_overlap_without_early_answer(browser, monkeypatch):
    mcp_started, live_started, attached = asyncio.Event(), asyncio.Event(), asyncio.Event()
    closed = []
    decide = AsyncMock()

    @asynccontextmanager
    async def published():
        owner = asyncio.current_task()
        mcp_started.set()
        await live_started.wait()
        await attached.wait()
        assert not browser.send_json.called
        yield None, {}
        assert asyncio.current_task() is owner
        closed.append("mcp")

    async def create(http, sdp):
        live_started.set()
        await mcp_started.wait()
        return "fixture", "answer"

    @asynccontextmanager
    async def attach(session):
        attached.set()
        yield AsyncMock()
        closed.append("side")

    async def bridge(ws, side, session, answer, bound, setup):
        assert answer == "answer" and bound is decide
        assert closed == []
        assert setup.keys() == {"live_ms", "mcp_ms", "sideband_ms"}
        assert all(t >= 0 for t in setup.values())
        closed.append("bridge")

    monkeypatch.setattr(agentplace, "published", published)
    monkeypatch.setattr(agentplace, "bind", lambda *_: decide)
    monkeypatch.setattr(live, "create", create)
    monkeypatch.setattr(live, "attach", attach)
    monkeypatch.setattr(sessions, "bridge", bridge)
    await asyncio.wait_for(sessions.voice(browser), 2)
    assert closed == ["bridge", "side", "mcp"]


async def test_mcp_failure_closes_unanswered_session(browser, monkeypatch):
    side = AsyncMock()

    @asynccontextmanager
    async def published():
        raise ValueError("bad schema")
        yield

    @asynccontextmanager
    async def attach(session):
        yield side

    monkeypatch.setattr(agentplace, "published", published)
    monkeypatch.setattr(live, "create", AsyncMock(return_value=("fixture", "answer")))
    monkeypatch.setattr(live, "attach", attach)
    await asyncio.wait_for(sessions.voice(browser), 2)
    side.send.assert_awaited_once_with(json.dumps({"type": "session.close"}))
    browser.send_json.assert_awaited_once()
    assert "Agentplace MCP failed" in browser.send_json.await_args.args[0]["message"]


async def test_voice_failure_cancels_pending_mcp(browser, monkeypatch):
    started, stopped = asyncio.Event(), asyncio.Event()

    @asynccontextmanager
    async def published():
        try:
            started.set()
            await asyncio.Event().wait()
            yield None, {}
        finally:
            stopped.set()

    async def create(*args):
        await started.wait()
        raise TimeoutError()

    monkeypatch.setattr(agentplace, "published", published)
    monkeypatch.setattr(live, "create", create)
    await asyncio.wait_for(sessions.voice(browser), 2)
    assert stopped.is_set()
    assert "GPT-Live session failed" in browser.send_json.await_args.args[0]["message"]


async def test_invalid_endpoint_does_not_create_voice_session(browser, monkeypatch):
    monkeypatch.setenv("AGENTPLACE_MCP_URL", "http://example.test")
    create = AsyncMock()
    monkeypatch.setattr(live, "create", create)
    await sessions.voice(browser)
    create.assert_not_awaited()
