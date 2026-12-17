import asyncio
import json
import os
import re
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
from jsonschema import validate
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.schemas.booking import Decision
from app.services.transcript import passages


def endpoint():
    url = os.environ["AGENTPLACE_MCP_URL"]
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("HTTPS required")
    return url


@asynccontextmanager
async def published():
    url = endpoint()
    token = os.getenv("AGENTPLACE_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(headers=headers, timeout=12) as client:
        async with streamable_http_client(url, http_client=client) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {}
                cursor = None
                while True:
                    page = await session.list_tools(cursor=cursor)
                    tools.update({t.name: t.inputSchema for t in page.tools})
                    cursor = page.nextCursor
                    if not cursor:
                        break
                yield session, tools


def bind(session, tools):
    name = os.environ["AGENTPLACE_TOOL"]
    field = os.environ["AGENTPLACE_INPUT_FIELD"]
    schema = tools[name]
    validate({field: "{}"}, schema)

    async def decide(payload: dict) -> Decision:
        if "transcript" in payload:
            payload = {**payload, "transcript": passages(payload["transcript"])}
        args = {field: json.dumps(payload, ensure_ascii=False)}
        validate(args, schema)
        result = await session.call_tool(name, args)
        if result.isError:
            raise ValueError("MCP tool error")
        if result.structuredContent is not None:
            return Decision.model_validate(result.structuredContent)
        blocks = result.content
        # The published tool appends a session hint. Each decision uses a
        # self-contained snapshot so cancelled work cannot pollute a later turn.
        if (
            len(blocks) == 2
            and blocks[1].type == "text"
            and re.fullmatch(
                r"\[Session: [a-f0-9-]{36}\] Pass this as sessionId to continue this conversation\.",
                blocks[1].text.strip(),
            )
        ):
            blocks = blocks[:1]
        if len(blocks) != 1 or blocks[0].type != "text":
            raise ValueError("Unexpected response")
        return Decision.model_validate_json(blocks[0].text)

    return decide


@asynccontextmanager
async def connecting():
    """Overlap tool discovery with Live setup. Keep MCP scopes in their owning task."""
    endpoint()  # Reject invalid local configuration before creating a voice session.
    ready = asyncio.get_running_loop().create_future()
    release = asyncio.Event()

    async def hold_session():
        started = time.perf_counter()
        try:
            async with published() as (client, tools):
                decide = bind(client, tools)
                ready.set_result((decide, round((time.perf_counter() - started) * 1000)))
                await release.wait()
        except Exception as exc:
            if ready.done():
                raise
            # Let the caller close any Live session already being established.
            ready.set_exception(exc)

    async with asyncio.TaskGroup() as group:
        task = group.create_task(hold_session())
        try:
            yield ready
        finally:
            if not ready.done() or ready.cancelled():
                task.cancel()
            else:
                ready.exception()  # Observe errors even if Live failed first.
                release.set()
