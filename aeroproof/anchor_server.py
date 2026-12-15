"""Anchor store: a tiny append-only HTTP receiver for audit-chain heads (M8).

Runs as its *own* process/container with its *own* volume, so the service
that writes the audit log cannot reach the anchors it has published. That
separation is the whole point: a party who can rewrite the audit log file
still cannot rewrite what this store holds.

    python -m aeroproof anchor-server --port 8090 --path /anchors/anchors.jsonl

    PUT  /anchors/<seq>        body: {"ts","seq","head"}   201 stored · 200 identical · 409 conflict
    GET  /anchors              JSON Lines of every anchor
    GET  /health

Optional shared token: set AEROPROOF_ANCHOR_TOKEN; clients send
``Authorization: Bearer <token>``. Stdlib only, no dependencies. This is
a reference receiver; an S3 bucket with object lock, or any WORM store,
is the production equivalent and a configuration swap for the client.
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import REPO_ROOT

DEFAULT_STORE_PATH = REPO_ROOT / ".aeroproof" / "anchor-store.jsonl"


class AnchorStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def all(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def put(self, seq: int, record: dict) -> int:
        """201 stored, 200 identical already stored, 409 a different record for that seq exists."""
        with self._lock:
            for r in self.all():
                if int(r["seq"]) == seq:
                    return 200 if r.get("head") == record.get("head") else 409
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": record["ts"], "seq": seq, "head": record["head"]}) + "\n")
            return 201


def make_handler(store: AnchorStore, token: str | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AeroProofAnchorStore/0.1"

        def _send(self, status: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorised(self) -> bool:
            if not token:
                return True
            return self.headers.get("Authorization", "") == f"Bearer {token}"

        def do_GET(self):  # noqa: N802
            if self.path == "/health":
                return self._send(200, json.dumps({"status": "ok", "anchors": len(store.all())}).encode())
            if self.path == "/anchors":
                body = "".join(json.dumps(r) + "\n" for r in store.all()).encode()
                return self._send(200, body, "application/x-ndjson")
            self._send(404, b'{"error":"not found"}')

        def do_PUT(self):  # noqa: N802
            if not self._authorised():
                return self._send(401, b'{"error":"bad token"}')
            if not self.path.startswith("/anchors/"):
                return self._send(404, b'{"error":"not found"}')
            try:
                seq = int(self.path.rsplit("/", 1)[1])
                length = int(self.headers.get("Content-Length", "0"))
                rec = json.loads(self.rfile.read(length))
                if int(rec["seq"]) != seq or not rec.get("head") or not rec.get("ts"):
                    raise ValueError("seq/head/ts missing or inconsistent")
            except (ValueError, KeyError, json.JSONDecodeError) as exc:
                return self._send(400, json.dumps({"error": str(exc)}).encode())
            status = store.put(seq, rec)
            self._send(status, json.dumps({"seq": seq, "stored": status == 201, "conflict": status == 409}).encode())

        def do_DELETE(self):  # noqa: N802 — append-only by construction
            self._send(405, b'{"error":"anchors are append-only"}')

        def log_message(self, *args):  # quiet
            return None

    return Handler


def serve(host: str = "0.0.0.0", port: int = 8090, path: Path | None = None, token: str | None = None) -> ThreadingHTTPServer:
    store = AnchorStore(path or DEFAULT_STORE_PATH)
    server = ThreadingHTTPServer((host, port), make_handler(store, token or os.getenv("AEROPROOF_ANCHOR_TOKEN")))
    return server
