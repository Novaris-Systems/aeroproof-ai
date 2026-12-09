"""Append-only JSON Lines audit log (MX-GV-001 §6).

One event per line. Nothing is ever rewritten or deleted; the current
state of any run or action is derived by replaying the log. That makes
the log itself the evidence the business requirements ask for (BR-08) and
removes the possibility of a "quiet edit" to an approval record.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import REPO_ROOT

DEFAULT_AUDIT_PATH = REPO_ROOT / ".aeroproof" / "audit.jsonl"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class AuditLog:
    path: Path = field(default_factory=lambda: DEFAULT_AUDIT_PATH)

    def append(self, event: str, **data: Any) -> dict:
        record = {"ts": now_iso(), "event": event, **data}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        return record

    def read(self) -> Iterator[dict]:
        if not self.path.exists():
            return iter(())
        with self.path.open(encoding="utf-8") as fh:
            lines = [json.loads(line) for line in fh if line.strip()]
        return iter(lines)

    def for_run(self, run_id: str) -> list[dict]:
        return [r for r in self.read() if r.get("run_id") == run_id]
