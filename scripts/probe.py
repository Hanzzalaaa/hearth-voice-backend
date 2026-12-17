import asyncio
import json
import os
import sys

from app.core.config import missing
from app.integrations.agentplace import bind, published
from app.services.booking import now


async def probe():
    if not os.getenv("AGENTPLACE_MCP_URL"):
        sys.exit("Missing published AGENTPLACE_MCP_URL")
    async with asyncio.timeout(20):
        async with published() as (session, tools):
            print(json.dumps(tools, indent=2))
            if "--call" in sys.argv:
                if set(missing()) & {"AGENTPLACE_TOOL", "AGENTPLACE_INPUT_FIELD"}:
                    raise ValueError("Set tool and field")
                response = await bind(session, tools)(
                    {
                        "session": "probe",
                        "operation": "dry-run",
                        "revision": 1,
                        "now": now().isoformat(),
                        "draft": {},
                        "awaiting_confirmation": False,
                        "transcript": [
                            {
                                "type": "session.input_transcript.delta",
                                "start_ms": 0,
                                "end_ms": 1000,
                                "delta": "I need plumbing",
                            }
                        ],
                    }
                )
                if response.action != "ask" or response.service != "Plumbing":
                    raise ValueError("Unexpected decision")
                print(response.model_dump_json())


if __name__ == "__main__":
    asyncio.run(probe())
