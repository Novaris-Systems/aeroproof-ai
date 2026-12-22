"""Approver identity and signed decisions (M7), credential lifecycle (M9).

Until M6 an approver typed a name and a tier and the gate trusted both.
M7 replaced the typed tier with a registry the operator controls and made
each decision carry an HMAC-SHA256 signature over its content, so a
replayed log shows not only *that* a decision was made but that the named
approver's key made it.

M9 gives each approver a **list of keys** instead of one secret, so a
credential can be rotated, expire, or be revoked without touching history:

* a decision records the ``key_id`` that signed it;
* ``verify_decision`` checks the signature with *that* key and then checks
  the decision time against the key's validity window — a decision signed
  **before** a key expired or was revoked still verifies; one timestamped
  **after** is a failure ("signed with a revoked key");
* ``authenticate`` accepts any key that is valid *now*, so rotation has a
  grace window: add a new key, let the old one expire.

Registry: a JSON file, by default ``.aeroproof/approvers.json`` (not
committed; ``approvers.example.json`` is the template), or the path in
``AEROPROOF_APPROVERS``::

    {"ruba": {"name": "Ruba Anwar", "tier": 3,
              "keys": [{"kid": "k1", "secret": "...", "created": "2026-12-16T10:00:00+00:00",
                        "expires": null, "revoked": null}]}}

The M7 shape (``"secret": "..."`` and no ``keys``) still loads; it is read
as one key with id ``k0`` and no expiry, and rewritten in the new shape on
the first ``rotate``. Secrets never enter the log; only signatures and key
ids do.

What this is: a prototype of signed, registry-backed decisions with a
credential lifecycle. What this is not: single sign-on or a secrets
manager — the registry is still a file the operator protects.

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
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import REPO_ROOT

DEFAULT_REGISTRY_PATH = REPO_ROOT / ".aeroproof" / "approvers.json"
EXAMPLE_REGISTRY_PATH = REPO_ROOT / "approvers.example.json"
LEGACY_KEY_ID = "k0"


class IdentityError(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Key:
    kid: str
    secret: str
    created: str
    expires: str | None = None
    revoked: str | None = None

    def status_at(self, at: datetime) -> str:
        """'active' | 'expired' | 'revoked' | 'not yet valid' at the given instant."""
        if self.revoked and at >= _parse_ts(self.revoked):
            return "revoked"
        if self.expires and at >= _parse_ts(self.expires):
            return "expired"
        if at < _parse_ts(self.created):
            return "not yet valid"
        return "active"

    def to_dict(self) -> dict:
        return {"kid": self.kid, "secret": self.secret, "created": self.created,
                "expires": self.expires, "revoked": self.revoked}


@dataclass(frozen=True)
class Approver:
    """An authenticated approver. ``secret``/``key_id`` are the key that authenticated
    (or, for registry lookups, the newest active key) so a decision can be signed."""
    approver_id: str
    name: str
    tier: int
    secret: str
    key_id: str = LEGACY_KEY_ID
    keys: tuple[Key, ...] = field(default=(), compare=False, repr=False)
    email: str | None = None


def _registry_path() -> Path:
    return Path(os.getenv("AEROPROOF_APPROVERS") or DEFAULT_REGISTRY_PATH)


class ApproverRegistry:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _registry_path()
        self._names: dict[str, tuple[str, int]] = {}
        self._keys: dict[str, list[Key]] = {}
        self._emails: dict[str, str] = {}
        self._mtime: float | None = None
        self._load()

    def _load(self) -> None:
        names: dict[str, tuple[str, int]] = {}
        keys_by: dict[str, list[Key]] = {}
        emails: dict[str, str] = {}
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for aid, rec in raw.items():
                if aid.startswith("_"):
                    continue
                tier = int(rec["tier"])
                if tier not in (0, 1, 2, 3):
                    raise IdentityError(f"approver {aid}: tier must be 0-3")
                keys_by[aid] = self._load_keys(aid, rec)
                names[aid] = (rec.get("name", aid), tier)
                if rec.get("email"):
                    emails[aid] = rec["email"].lower()
            self._mtime = self.path.stat().st_mtime
        self._names, self._keys, self._emails = names, keys_by, emails

    def refresh(self) -> bool:
        """Re-read the file if it changed on disk (a rotation or revocation made by the CLI
        while the API is running). Returns True when it reloaded."""
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            mtime = None
        if mtime != self._mtime:
            self._load()
            return True
        return False

    @staticmethod
    def _load_keys(aid: str, rec: dict) -> list[Key]:
        if "keys" in rec:
            keys = []
            for k in rec["keys"]:
                if not k.get("secret") or not k.get("kid"):
                    raise IdentityError(f"approver {aid}: every key needs 'kid' and 'secret'")
                keys.append(Key(k["kid"], k["secret"], k.get("created") or "1970-01-01T00:00:00+00:00",
                                k.get("expires"), k.get("revoked")))
            if len({k.kid for k in keys}) != len(keys):
                raise IdentityError(f"approver {aid}: duplicate key id")
            if not keys:
                raise IdentityError(f"approver {aid}: no keys")
            return keys
        if not rec.get("secret"):  # M7 shape
            raise IdentityError(f"approver {aid}: secret is empty")
        return [Key(LEGACY_KEY_ID, rec["secret"], "1970-01-01T00:00:00+00:00")]

    # ---- read -----------------------------------------------------------------
    @property
    def available(self) -> bool:
        return bool(self._names)

    def ids(self) -> list[str]:
        return sorted(self._names)

    def keys(self, approver_id: str) -> list[Key]:
        if approver_id not in self._keys:
            raise IdentityError(f"unknown approver id {approver_id!r}")
        return list(self._keys[approver_id])

    def _approver(self, approver_id: str, key: Key) -> Approver:
        name, tier = self._names[approver_id]
        return Approver(approver_id, name, tier, key.secret, key.kid, tuple(self._keys[approver_id]),
                        self._emails.get(approver_id))

    def by_email(self, email: str, at: datetime | None = None) -> Approver:
        """Gateway identity (M10): the proxy has authenticated ``email``; map it to a registry entry.
        The tier comes from here, never from the gateway. The approver's newest active key signs the record."""
        wanted = (email or "").lower()
        for aid, e in self._emails.items():
            if e == wanted:
                return self.get(aid, at)
        raise IdentityError(f"authenticated user {email!r} is not a registered approver")

    def get(self, approver_id: str, at: datetime | None = None) -> Approver:
        """The approver with their newest *active* key (for signing). Raises if no key is active."""
        at = at or _now()
        keys = self.keys(approver_id)
        active = [k for k in keys if k.status_at(at) == "active"]
        if not active:
            raise IdentityError(f"approver {approver_id!r} has no active key (rotate or re-issue one)")
        return self._approver(approver_id, max(active, key=lambda k: k.created))

    def authenticate(self, approver_id: str, secret: str, at: datetime | None = None) -> Approver:
        """Accept any key that is active at ``at``. Constant-time compare over every key so the
        timing does not reveal which one matched."""
        at = at or _now()
        keys = self.keys(approver_id)
        matched = None
        for k in keys:
            if hmac.compare_digest(k.secret.encode(), (secret or "").encode()):
                matched = k
        if matched is None:
            raise IdentityError(f"bad credential for approver {approver_id!r}")
        status = matched.status_at(at)
        if status != "active":
            raise IdentityError(f"credential for approver {approver_id!r} is {status} (key {matched.kid})")
        return self._approver(approver_id, matched)

    # ---- write (lifecycle) ----------------------------------------------------
    def _save(self) -> None:
        out: dict = {"_comment": "AeroProof AI approver registry. Keep this file out of git. "
                                 "tier per MX-GV-001 §2; keys: kid/secret/created/expires/revoked (ISO-8601, UTC)."}
        for aid in self.ids():
            name, tier = self._names[aid]
            out[aid] = {"name": name, "tier": tier, "keys": [k.to_dict() for k in self._keys[aid]]}
            if aid in self._emails:
                out[aid]["email"] = self._emails[aid]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def rotate(self, approver_id: str, grace: timedelta = timedelta(hours=24), at: datetime | None = None) -> Key:
        """Issue a fresh key; every currently active key expires after ``grace`` (0 = at once).
        Returns the new key — the only time its secret is shown. Writes the registry."""
        at = at or _now()
        keys = self.keys(approver_id)
        cutoff = (at + grace).isoformat(timespec="seconds")
        updated = []
        for k in keys:
            if k.status_at(at) == "active" and (not k.expires or _parse_ts(k.expires) > at + grace):
                k = Key(k.kid, k.secret, k.created, cutoff, k.revoked)
            updated.append(k)
        n = 1 + max((int(k.kid[1:]) for k in keys if k.kid[1:].isdigit()), default=0)
        new = Key(f"k{n}", _secrets.token_urlsafe(24), at.isoformat(timespec="seconds"))
        self._keys[approver_id] = updated + [new]
        self._save()
        return new

    def revoke(self, approver_id: str, kid: str, at: datetime | None = None) -> Key:
        """Revoke one key immediately. Decisions it signed before ``at`` stay valid."""
        at = at or _now()
        keys = self.keys(approver_id)
        if kid not in {k.kid for k in keys}:
            raise IdentityError(f"approver {approver_id!r} has no key {kid!r}")
        revoked = None
        updated = []
        for k in keys:
            if k.kid == kid:
                if k.revoked:
                    raise IdentityError(f"key {kid!r} is already revoked")
                k = revoked = Key(k.kid, k.secret, k.created, k.expires, at.isoformat(timespec="seconds"))
            updated.append(k)
        self._keys[approver_id] = updated
        self._save()
        return revoked

    @staticmethod
    def write_template(path: Path, overwrite: bool = False) -> Path:
        if path.exists() and not overwrite:
            raise IdentityError(f"{path} exists; pass overwrite to replace it")
        created = _now().isoformat(timespec="seconds")

        def entry(name, tier, email):
            return {"name": name, "tier": tier, "email": email,
                    "keys": [{"kid": "k1", "secret": _secrets.token_urlsafe(24), "created": created,
                              "expires": None, "revoked": None}]}

        template = {
            "_comment": "AeroProof AI approver registry. Keep this file out of git. tier per MX-GV-001 §2; "
                        "keys: kid/secret/created/expires/revoked (ISO-8601, UTC). Rotate with: aeroproof approvers rotate <id>. "
                        "email: identity asserted by the auth gateway (M10).",
            "ruba": entry("Ruba Anwar", 3, "ruba@example.test"),
            "opsdir": entry("Operations Director", 2, "opsdir@example.test"),
            "duty": entry("Duty Manager", 1, "duty@example.test"),
            "agent": entry("Customer Service Agent", 0, "agent@example.test"),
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
    """(ok, reason) for one decision record. Unsigned records are reported, not failed.

    The signature is checked with the key named by ``key_id`` (M7 records carry none and
    are checked against the legacy key ``k0``, or, failing that, every key). A key that was
    later rotated out still verifies the decisions it signed while valid; a decision
    timestamped after the key expired or was revoked is a failure."""
    if record.get("identity") not in {"signed", "sso"}:
        return True, record.get("identity", "unverified")
    aid = record.get("approver_id")
    try:
        keys = registry.keys(aid)
        name, tier = registry._names[aid]
    except IdentityError:
        return False, f"signed by unknown approver id {aid!r}"
    kid = record.get("key_id")
    candidates = [k for k in keys if k.kid == kid] if kid else ([k for k in keys if k.kid == LEGACY_KEY_ID] or keys)
    if kid and not candidates:
        return False, f"signed with unknown key {kid!r}"
    key = next((k for k in candidates if hmac.compare_digest(sign_decision(record, k.secret), record.get("signature", ""))), None)
    if key is None:
        return False, "signature does not match"
    if int(record.get("approver_tier", -1)) != tier:
        return False, f"recorded tier {record.get('approver_tier')} != registry tier {tier}"
    at = _parse_ts(record.get("ts"))
    if at is not None:
        status = key.status_at(at)
        if status != "active":
            return False, f"signed with {status} key {key.kid}"
    return True, record["identity"]
