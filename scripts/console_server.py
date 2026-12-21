"""Local manual-testing console: serves console/ plus read-only call logs and lead presets.

python scripts/console_server.py --port 8800
Binds 127.0.0.1 only. Serves nothing outside console/ and calls/<id>/{call.json,audio.wav}, so .env is never exposed.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ria.config import CALLS_DIR  # noqa: E402

CONSOLE = ROOT / "console"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
         ".json": "application/json", ".wav": "audio/wav"}


def presets() -> list[dict]:
    base = json.loads((ROOT / "data" / "lead.json").read_text())["lead"]
    out = [{"id": "rohan_default", "label": "Rohan (data/lead.json)", "lead": base}]
    try:
        import yaml
        for p in yaml.safe_load((ROOT / "improve" / "personas.yaml").read_text())["personas"]:
            if p.get("lead_patch"):
                lead = copy.deepcopy(base)
                lead.update(p["lead_patch"])
                out.append({"id": p["id"], "label": f"{p['id']} lead", "lead": lead})
    except Exception:  # noqa: BLE001 - yaml is optional for the console
        pass
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code: int, body: bytes, ctype: str = "text/plain") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            return self.send(200, (CONSOLE / "index.html").read_bytes(), TYPES[".html"])
        if path == "/api/targets":
            import os
            return self.send(200, os.environ.get("RIA_CONSOLE_TARGETS", "[]").encode(), TYPES[".json"])
        if path == "/api/leads":
            return self.send(200, json.dumps(presets(), ensure_ascii=False).encode(), TYPES[".json"])
        m = re.fullmatch(r"/calls/([A-Za-z0-9_.-]+)/(call\.json|audio\.wav)", path)
        if m and ".." not in m.group(1):
            f = CALLS_DIR / m.group(1) / m.group(2)
            if f.is_file():
                return self.send(200, f.read_bytes(), TYPES[f.suffix])
            return self.send(404, b"not written yet")
        return self.send(404, b"not found")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8800)
    a = ap.parse_args()
    print(f"console on http://localhost:{a.port}  (call logs from {CALLS_DIR})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
