"""Mock authentication gateway for the forward-auth pattern (M10).

In production an OIDC proxy (oauth2-proxy, Authelia, Pomerium, a cloud IAP)
sits in front of the reverse proxy, authenticates the browser with the
organisation's identity provider, and passes the verified identity to the
application as headers (``X-Forwarded-User``, ``X-Forwarded-Email``). The
application never sees a password.

This module is the *shape* of that component for development and CI: a
stdlib HTTP server that answers Caddy's ``forward_auth`` sub-request.

    GET /verify   with  Authorization: Basic <email:password>
                  → 200 + X-Forwarded-User / X-Forwarded-Email   (authenticated)
                  → 401 + WWW-Authenticate: Basic                  (not)
    GET /health

Users live in a JSON file (``gateway-users.json``): ``{"email": {"name":
..., "password_sha256": ...}}``. ``auth-gateway init`` writes one with
random passwords and prints them once. Replace this whole process with a
real OIDC proxy; the API does not change, because it only reads headers
that the proxy sets and that Caddy guards with a shared proxy secret.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets as _secrets
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import REPO_ROOT

DEFAULT_USERS_PATH = REPO_ROOT / ".aeroproof" / "gateway-users.json"


def _sha(p: str) -> str:
    return hashlib.sha256(p.encode("utf-8")).hexdigest()


class GatewayUsers:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.users: dict[str, dict] = {}
        if path.exists():
            self.users = {k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if not k.startswith("_")}

    def check(self, email: str, password: str) -> dict | None:
        u = self.users.get(email.lower())
        if u and _secrets.compare_digest(u.get("password_sha256", ""), _sha(password)):
            return u
        return None

    @staticmethod
    def write_template(path: Path, emails: dict[str, str], overwrite: bool = False) -> dict[str, str]:
        """emails: {email: display name}. Returns the plaintext passwords (shown once, never stored)."""
        if path.exists() and not overwrite:
            raise FileExistsError(f"{path} exists")
        plain = {e: _secrets.token_urlsafe(12) for e in emails}
        data = {"_comment": "Mock auth gateway users. Dev/CI only — replace the gateway with an OIDC proxy in production."}
        for e, name in emails.items():
            data[e.lower()] = {"name": name, "password_sha256": _sha(plain[e])}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return plain


def make_handler(users: GatewayUsers):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AeroProofMockGateway/0.1"

        def _send(self, status: int, body: bytes = b"", headers: dict | None = None) -> None:
            self.send_response(status)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            # Caddy's forward_auth keeps the original query string on the sub-request
            # (/verify?run_id=...), so match on the path alone.
            path = urlsplit(self.path).path
            if path == "/health":
                return self._send(200, json.dumps({"status": "ok", "users": len(users.users)}).encode(),
                                  {"Content-Type": "application/json"})
            if path != "/verify":
                return self._send(404)
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Basic "):
                try:
                    email, password = base64.b64decode(auth[6:]).decode("utf-8").split(":", 1)
                except Exception:
                    email, password = "", ""
                u = users.check(email, password)
                if u:
                    return self._send(200, b"", {"X-Forwarded-User": u["name"], "X-Forwarded-Email": email.lower()})
            self._send(401, b"authentication required", {"WWW-Authenticate": 'Basic realm="AeroProof approvals"'})

        def log_message(self, *args):
            return None

    return Handler


def serve(host: str = "0.0.0.0", port: int = 8091, path: Path | None = None) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(GatewayUsers(path or DEFAULT_USERS_PATH)))
