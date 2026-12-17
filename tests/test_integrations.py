import json
from unittest.mock import AsyncMock

import httpx
import pytest
from mcp.types import CallToolResult, TextContent

from app.integrations import agentplace, live


async def test_create(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")

    def reply(req):
        assert req.url.path == "/v1/live/sessions"
        assert req.headers["Authorization"] == "Bearer fixture"
        body = json.loads(req.content)
        assert body["session"]["delegation"] == {"type": "client"}
        assert body["session"]["model"] == "gpt-live-1.1"
        assert body["session"]["audio"]["output"]["voice"] == "meridian"
        assert body["session"]["input"] == [
            {
                "type": "message",
                "role": "developer",
                "content": [{"type": "input_text", "text": live.GREETING}],
            }
        ]
        assert "Speak first" in live.GREETING and "yield immediately" in live.GREETING
        instructions = body["session"]["instructions"]
        assert instructions == live.PROMPT
        for heading in (
            "Scope:",
            "Backchannel policy:",
            "Interruption policy:",
            "Delegation policy:",
            "Backend tools:",
            "Delegate to the backend when:",
            "Do not delegate when:",
        ):
            assert heading in instructions.splitlines()
        assert "Do you know Python?" in instructions
        assert "off-topic" in instructions.split("Do not delegate when:")[1]
        assert body["transport"] == {"type": "webrtc", "sdp": "offer"}
        return httpx.Response(201, json={"session": {"id": "sid"}, "transport": {"sdp": "answer"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        assert await live.create(client, "offer") == ("sid", "answer")


async def test_published_schema(monkeypatch):
    monkeypatch.setenv("AGENTPLACE_TOOL", "fixture")
    monkeypatch.setenv("AGENTPLACE_INPUT_FIELD", "request")
    session = AsyncMock()
    schema = {
        "type": "object",
        "required": ["request"],
        "properties": {"request": {"type": "string"}},
    }
    call = agentplace.bind(session, {"fixture": schema})
    result = {
        "action": "ask",
        "name": None,
        "date": None,
        "time": None,
        "service": "AC Repair",
        "question": "When?",
    }
    session.call_tool.return_value = CallToolResult(
        content=[TextContent(type="text", text=json.dumps(result))]
    )
    assert (await call({})).service == "AC Repair"
    hint = TextContent(
        type="text",
        text="[Session: 00000000-0000-0000-0000-000000000000] Pass this as sessionId to continue this conversation.",
    )
    session.call_tool.return_value.content.append(hint)
    assert (await call({})).service == "AC Repair"
    hint.text = "Another decision"
    with pytest.raises(ValueError):
        await call({})
    session.call_tool.return_value = CallToolResult(content=[], isError=True)
    with pytest.raises(ValueError):
        await call({})
