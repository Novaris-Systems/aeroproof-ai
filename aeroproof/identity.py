"""Approver identity and signed decisions (M7).

Until M6 an approver typed a name and a tier and the gate trusted both.
This module replaces the typed tier with a registry the operator controls
and makes each decision carry an HMAC-SHA256 signature over its content,
so a replayed log can show not only *that* a decision was made but that
the named approver's key made it.

Registry: a JSON file, by default ``.aeroproof/approvers.json`` (not
committed; ``approvers.example.json`` is the template), or the path in
``AEROPROOF_APPROVERS``::

    {"ruba":  {"name": "Ruba Anwar",  "tier": 3, "secret": "..."},
     "duty1": {"name": "Duty Manager", "tier": 1, "secret": "..."}}

Secrets are random strings the operator generates (``aeroproof approvers
init`` writes a template with fresh ones). They never enter the log; only
the signature does.

What this is: a prototype of *signed, registry-backed* decisions, so the
gate no longer trusts a typed tier.
What this is not: single sign-on, key rotation, or a secrets manager.
Those stay on the gap list.

Unverified mode: when no registry exists the CLI still accepts a typed
tier, and the log records ``identity: "unverified"`` on that decision, so
a reviewer can tell the two apart. The API never accepts a typed tier.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets as _secrets
from dataclasses import dataclass
from pathlib import Path

from .config import REPO_ROOT

DEFAULT_REGISTRY_PATH = REPO_ROOT / ".aeroproof" / "approvers.json"
EXAMPLE_REGISTRY_PATH = REPO_ROOT / "approvers.example.json"


class IdentityError(Exception):
    pass


@dataclass(frozen=True)
class Approver:
    approver_id: str
    name: str
    tier: int
    secret: str
    email: str | None = None


def _registry_path() -> Path:
    return Path(os.getenv("AEROPROOF_APPROVERS") or DEFAULT_REGISTRY_PATH)


class ApproverRegistry:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _registry_path()
        self._approvers: dict[str, Approver] = {}
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for aid, rec in raw.items():
                if aid.startswith("_"):
                    continue
                tier = int(rec["tier"])
                if tier not in (0, 1, 2, 3):
                    raise IdentityError(f"approver {aid}: tier must be 0-3")
                if not rec.get("secret"):
                    raise IdentityError(f"approver {aid}: secret is empty")
                self._approvers[aid] = Approver(aid, rec.get("name", aid), tier, rec["secret"],
                                                (rec.get("email") or None) and rec["email"].lower())

    @property
    def available(self) -> bool:
        return bool(self._approvers)

    def ids(self) -> list[str]:
        return sorted(self._approvers)

    def get(self, approver_id: str) -> Approver:
        try:
            return self._approvers[approver_id]
        except KeyError:
            raise IdentityError(f"unknown approver id {approver_id!r}") from None

    def by_email(self, email: str) -> Approver:
        """Gateway identity: the proxy has authenticated ``email``; map it to a registry entry (tier comes from here)."""
        for a in self._approvers.values():
            if a.email and a.email == (email or "").lower():
                return a
        raise IdentityError(f"authenticated user {email!r} is not a registered approver")

    def authenticate(self, approver_id: str, secret: str) -> Approver:
        a = self.get(approver_id)
        if not hmac.compare_digest(a.secret.encode(), (secret or "").encode()):
            raise IdentityError(f"bad credential for approver {approver_id!r}")
        return a

    @staticmethod
    def write_template(path: Path, overwrite: bool = False) -> Path:
        if path.exists() and not overwrite:
            raise IdentityError(f"{path} exists; pass overwrite to replace it")
        template = {
            "_comment": "AeroProof AI approver registry. Keep this file out of git. tier per MX-GV-001 §2.",
            "ruba": {"name": "Ruba Anwar", "tier": 3, "email": "ruba@example.test", "secret": _secrets.token_urlsafe(24)},
            "opsdir": {"name": "Operations Director", "tier": 2, "email": "opsdir@example.test", "secret": _secrets.token_urlsafe(24)},
            "duty": {"name": "Duty Manager", "tier": 1, "email": "duty@example.test", "secret": _secrets.token_urlsafe(24)},
            "agent": {"name": "Customer Service Agent", "tier": 0, "email": "agent@example.test", "secret": _secrets.token_urlsafe(24)},
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(template, indent=2) + "\n", encoding="utf-8")
        return path


# ---- signatures -------------------------------------------------------------
SIGNED_FIELDS = ("event", "action_id", "run_id", "approver", "approver_id", "approver_tier", "comment", "required_tier", "ts", "identity", "email")


def decision_payload(record: dict) -> bytes:
    body = {k: record.get(k) for k in SIGNED_FIELDS}
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")


def sign_decision(record: dict, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), decision_payload(record), hashlib.sha256).hexdigest()


def verify_decision(record: dict, registry: ApproverRegistry) -> tuple[bool, str]:
    """(ok, reason) for one decision record. Unsigned records are reported, not failed."""
    if record.get("identity") not in {"signed", "sso"}:
        return True, record.get("identity", "unverified")
    aid = record.get("approver_id")
    try:
        a = registry.get(aid)
    except IdentityError:
        return False, f"signed by unknown approver id {aid!r}"
    expected = sign_decision(record, a.secret)
    if not hmac.compare_digest(expected, record.get("signature", "")):
        return False, "signature does not match"
    if int(record.get("approver_tier", -1)) != a.tier:
        return False, f"recorded tier {record.get('approver_tier')} != registry tier {a.tier}"
    return True, record["identity"]
