import json
from unittest.mock import AsyncMock

import pytest

from app.core.config import ORIGIN
from app.main import app


async def connect(origin):
    receive = AsyncMock(return_value={"type": "websocket.connect"})
    send = AsyncMock()
    await app(
        dict(
            type="websocket",
            scheme="ws",
            path="/voice",
            root_path="",
            query_string=b"",
            headers=[(b"origin", origin.encode())],
        ),
        receive,
        send,
    )
    return [call.args[0] for call in send.await_args_list]


async def test_origin_and_configuration(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert (await connect("https://example.com"))[0]["code"] == 1008
    events = await connect(ORIGIN)
    assert events[0]["type"] == "websocket.accept"
    assert "OPENAI_API_KEY" in json.loads(events[1]["text"])["message"]
    assert events[-1]["type"] == "websocket.close"


async def test_spoken_hangup_closes_sideband_and_notifies_browser():
    import asyncio

    from app.api.sessions import bridge
    from scripts.benchmark import fragment

    class Side:
        def __init__(self):
            self.finished = asyncio.Event()
            self.commands = []

        async def send(self, raw):
            self.commands.append(json.loads(raw))
            self.finished.set()

        async def __aiter__(self):
            yield json.dumps(fragment("Can you cut"))
            yield json.dumps(fragment(" off the call?", t=300))
            await self.finished.wait()
            yield json.dumps({"type": "session.closed"})

    side = Side()
    browser = AsyncMock()
    browser.receive_text = asyncio.Event().wait
    decide = AsyncMock()
    await asyncio.wait_for(bridge(browser, side, "fixture", "answer", decide), 3)
    assert side.commands == [{"type": "session.close"}]
    assert browser.send_json.await_args.args[0]["type"] == "closed"
    decide.assert_not_called()


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Bye", True),
        ("Bye bye!", True),
        ("Please hang up", True),
        ("Goodbye", True),
        ("Can you cut off the call?", True),
        ("wait", False),
        ("No", False),
        ("don't hang up", False),
        ("Bye, wait a second", False),
        ("Can you end the call after I confirm?", False),
        ("Cancel my booking", False),
    ],
)
def test_hangup_intent(text, expected):
    from app.services.transcript import requests_hangup
    from scripts.benchmark import fragment

    assert (
        requests_hangup(
            [fragment("No"), fragment("Have a good day", "output", 200), fragment(text, t=600)]
        )
        == expected
    )
    assert not requests_hangup([fragment("Bye", "output")])
