"""Append-only, hash-chained JSON Lines audit log (MX-GV-001 §6).

One event per line. Nothing is ever rewritten or deleted; the current
state of any run or action is derived by replaying the log. That makes
the log itself the evidence the business requirements ask for (BR-08) and
removes the possibility of a "quiet edit" to an approval record.

Tamper evidence (M6): every record carries ``seq`` (its position),
``prev_hash`` (the hash of the record before it) and ``hash`` (SHA-256 of
the record's canonical JSON without ``hash``). ``AuditLog.verify()``
recomputes the chain; any edited, removed or reordered line breaks it at
that point and the break is reported. Lines written before M6 have no
``hash`` and are reported as *unchained*, not as tampered.

This is tamper-*evident*, not tamper-*proof*: an attacker who can rewrite
the whole file can rebuild the chain. Anchoring the latest hash somewhere
the writer cannot change (a WORM bucket, a signed log) is the production
step and is listed in the gap list, not claimed here.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import REPO_ROOT

DEFAULT_AUDIT_PATH = REPO_ROOT / ".aeroproof" / "audit.jsonl"
GENESIS = "0" * 64


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_hash(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    total: int
    chained: int
    unchained: int
    first_break: int | None  # seq of the first bad record, if any
    reason: str
    head: str  # hash of the last chained record, or GENESIS


@dataclass
class AuditLog:
    path: Path = field(default_factory=lambda: DEFAULT_AUDIT_PATH)

    # ---- write ------------------------------------------------------------
    def _tail(self) -> tuple[int, str]:
        """(next seq, hash of last record) — read from the file so a restart continues the chain."""
        last_seq, last_hash = -1, GENESIS
        for rec in self.read():
            if "hash" in rec:
                last_seq, last_hash = int(rec.get("seq", last_seq + 1)), rec["hash"]
            else:
                last_seq += 1
        return last_seq + 1, last_hash

    def append(self, event: str, ts: str | None = None, **data: Any) -> dict:
        seq, prev = self._tail()
        record = {"ts": ts or now_iso(), "event": event, **data, "seq": seq, "prev_hash": prev}
        record["hash"] = record_hash(record)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        return record

    # ---- read -------------------------------------------------------------
    def read(self) -> Iterator[dict]:
        if not self.path.exists():
            return iter(())
        with self.path.open(encoding="utf-8") as fh:
            lines = [json.loads(line) for line in fh if line.strip()]
        return iter(lines)

    def for_run(self, run_id: str) -> list[dict]:
        return [r for r in self.read() if r.get("run_id") == run_id]

    # ---- verify -----------------------------------------------------------
    def verify(self) -> VerifyResult:
        prev = GENESIS
        total = chained = unchained = 0
        expected_seq: int | None = None
        for i, rec in enumerate(self.read()):
            total += 1
            if "hash" not in rec:
                unchained += 1
                continue
            seq = rec.get("seq")
            if expected_seq is not None and seq != expected_seq:
                return VerifyResult(False, total, chained, unchained, seq, f"sequence gap: expected seq {expected_seq}, found {seq} (a line was removed or reordered)", prev)
            if rec.get("prev_hash") != prev:
                return VerifyResult(False, total, chained, unchained, seq, f"seq {seq}: prev_hash does not match the previous record (chain broken)", prev)
            if record_hash(rec) != rec["hash"]:
                return VerifyResult(False, total, chained, unchained, seq, f"seq {seq}: content hash mismatch (record was edited)", prev)
            prev = rec["hash"]
            chained += 1
            expected_seq = int(seq) + 1
        return VerifyResult(True, total, chained, unchained, None,
                            "chain intact" + (f"; {unchained} pre-M6 record(s) without hash" if unchained else ""), prev)
