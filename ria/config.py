from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
KNOWLEDGE_DIR = ROOT / "knowledge"
VERSIONS_DIR = Path(os.environ.get("RIA_VERSIONS_DIR", ROOT / "versions"))
CALLS_DIR = Path(os.environ.get("RIA_CALLS_DIR", ROOT / "calls"))

HOST = os.environ.get("RIA_HOST", "localhost")
PORT = int(os.environ.get("RIA_PORT", "8765"))
MAX_CONCURRENT_CALLS = int(os.environ.get("RIA_MAX_CALLS", "20"))
START_TIMEOUT_S = 10.0
MAX_FRAME_BYTES = 1 << 20  # 1 MiB per WebSocket message is far above any sane audio frame


def api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        env = ROOT / ".env"
        if env.exists():
            for line in env.read_text().splitlines():
                if line.strip().startswith("GEMINI_API_KEY="):
                    key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set (env var or .env)")
    return key
