import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
ORIGIN = os.getenv("BROWSER_ORIGIN", "http://localhost:3000")
REQUIRED = ("OPENAI_API_KEY", "AGENTPLACE_MCP_URL", "AGENTPLACE_TOOL", "AGENTPLACE_INPUT_FIELD")


def missing():
    return [key for key in REQUIRED if not os.getenv(key)]
