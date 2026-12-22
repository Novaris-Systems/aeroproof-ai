"""Observability (M11): metrics from the audit log, structured request logs, alert webhook.

Everything here is *derived* from the append-only audit log, so there is no
second store that could disagree with it. Three pieces:

* :func:`compute_metrics` — counts and latencies by tier, kind, status and
  identity; pending ages; chain / anchor / signature status. Labels never
  carry a person's name or id — only tiers, kinds, statuses — so the metrics
  endpoint can be scraped without leaking who approved what.
* :func:`render_prometheus` — the Prometheus text exposition (0.0.4) of that
  dict, hand-rolled so the project needs no client library.
* :class:`RequestLogger` — one JSON line per HTTP request (method, route
  template, status, duration, approver id when authenticated; never the
  Authorization header or a body). ``AEROPROOF_LOG_FORMAT=json|text|off``.
* :class:`Alerter` — POSTs a small JSON document to ``AEROPROOF_ALERT_WEBHOOK``
  when an action becomes overdue or an audit verification fails. Failures to
  deliver are counted, never raised: an alerting outage must not stop the
  gate. Nobody is paged by this prototype; the webhook is where a pager would
  be attached.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Callable

from .approvals import ApprovalGate
from .audit import AuditLog, now_iso
from .policy_rules import TIER_DECISION_MINUTES

TIERS = (0, 1, 2, 3)


# ---- metrics ----------------------------------------------------------------
def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    dt = datetime.fromisoformat(ts)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, round(q * (len(s) - 1))))
    return s[idx]


def compute_metrics(log: AuditLog, now: datetime | None = None, verify: dict | None = None) -> dict[str, Any]:
    """Derive operational metrics from the audit log.

    ``verify`` may carry the result of a full verification ({"chain": bool, "anchors": bool,
    "signatures": bool, "remote": bool|None}) so the endpoint can expose it without recomputing.
    """
    now = now or datetime.now(timezone.utc)
    rows = list(log.read())
    proposed_at: dict[str, tuple[datetime, int, str]] = {}  # action_id → (ts, tier, kind)
    counts: dict[tuple, int] = defaultdict(int)
    latency: dict[int, list[float]] = defaultdict(list)
    runs = 0
    for r in rows:
        ev = r.get("event")
        if ev == "run_started":
            runs += 1
        elif ev == "action_proposed":
            ts = _parse(r.get("proposed_at") or r.get("ts"))
            tier = int(r.get("required_tier", 0))
            proposed_at[r["action_id"]] = (ts, tier, r.get("kind", "unknown"))
            counts[("proposed", tier, r.get("kind", "unknown"))] += 1
        elif ev in ("action_approved", "action_rejected"):
            status = ev.removeprefix("action_")
            identity = r.get("identity", "unverified")
            tier = int(r.get("required_tier", proposed_at.get(r.get("action_id"), (None, 0, ""))[1]))
            counts[("decided", status, tier, identity)] += 1
            p = proposed_at.get(r.get("action_id"))
            t_dec = _parse(r.get("ts"))
            if p and p[0] and t_dec:
                latency[tier].append(max(0.0, (t_dec - p[0]).total_seconds()))
        elif ev == "action_executed":
            counts[("executed", r.get("system", "simulated"))] += 1
        elif ev == "action_overdue":
            counts[("overdue_flagged", int(r.get("required_tier", 0)))] += 1
        elif ev == "compensation_not_applicable":
            counts[("no_action", "compensation_not_applicable")] += 1
        elif ev == "compensation_individual_skipped":
            counts[("no_action", "compensation_individual_skipped")] += 1

    gate = ApprovalGate(log)
    pending = gate.pending()
    pending_by_tier: dict[int, list[float]] = defaultdict(list)
    pending_overdue: dict[int, int] = defaultdict(int)
    for a in pending:
        age = (now - _parse(a.proposed_at)).total_seconds() if a.proposed_at else 0.0
        pending_by_tier[a.required_tier].append(age)
        if a.overdue(now):
            pending_overdue[a.required_tier] += 1

    def by(kind: str) -> dict[str, int]:
        return {"|".join(str(x) for x in key[1:]): n for key, n in counts.items() if key[0] == kind}

    out: dict[str, Any] = {
        "generated_at": now.isoformat(timespec="seconds"),
        "runs_total": runs,
        "audit_records_total": len(rows),
        "actions_proposed_total": by("proposed"),
        "decisions_total": by("decided"),
        "executed_total": by("executed"),
        "overdue_flagged_total": by("overdue_flagged"),
        "no_action_total": by("no_action"),
        "pending_now": {str(t): len(pending_by_tier.get(t, [])) for t in TIERS},
        "pending_overdue_now": {str(t): pending_overdue.get(t, 0) for t in TIERS},
        "pending_age_seconds_max": {str(t): round(max(pending_by_tier.get(t, [0.0])), 3) for t in TIERS},
        "decision_latency_seconds": {
            str(t): {"count": len(v), "sum": round(sum(v), 3), "max": round(max(v), 3) if v else 0.0,
                     "p50": round(_quantile(v, 0.5), 3), "p95": round(_quantile(v, 0.95), 3),
                     "limit": TIER_DECISION_MINUTES[t] * 60}
            for t, v in ((t, latency.get(t, [])) for t in TIERS)
        },
    }
    if verify is not None:
        out["verify"] = verify
    return out


def render_prometheus(m: dict[str, Any], alerts: dict[str, int] | None = None) -> str:
    """Prometheus text exposition format 0.0.4."""
    lines: list[str] = []

    def metric(name: str, kind: str, help_: str, samples: list[tuple[dict, Any]]):
        lines.append(f"# HELP {name} {help_}")
        lines.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            lab = ",".join(f'{k}="{v}"' for k, v in labels.items())
            lines.append(f"{name}{{{lab}}} {value}" if lab else f"{name} {value}")

    metric("aeroproof_runs_total", "counter", "Workflow runs recorded in the audit log", [({}, m["runs_total"])])
    metric("aeroproof_audit_records_total", "counter", "Lines in the append-only audit log", [({}, m["audit_records_total"])])
    metric("aeroproof_actions_proposed_total", "counter", "Actions proposed to the approval gate, by required tier and kind",
           [({"tier": k.split("|")[0], "kind": k.split("|")[1]}, v) for k, v in sorted(m["actions_proposed_total"].items())])
    metric("aeroproof_decisions_total", "counter", "Human decisions, by status, required tier and identity mode",
           [({"status": k.split("|")[0], "tier": k.split("|")[1], "identity": k.split("|")[2]}, v)
            for k, v in sorted(m["decisions_total"].items())])
    metric("aeroproof_executed_total", "counter", "Approved actions executed (simulated systems), by system",
           [({"system": k}, v) for k, v in sorted(m["executed_total"].items())])
    metric("aeroproof_overdue_flagged_total", "counter", "action_overdue events written by the sweep, by tier",
           [({"tier": k}, v) for k, v in sorted(m["overdue_flagged_total"].items())])
    metric("aeroproof_no_action_total", "counter", "Logged reasons where no action was proposed",
           [({"reason": k}, v) for k, v in sorted(m["no_action_total"].items())])
    metric("aeroproof_pending_actions", "gauge", "Actions awaiting a human decision now, by tier",
           [({"tier": t}, v) for t, v in m["pending_now"].items()])
    metric("aeroproof_pending_overdue_actions", "gauge", "Pending actions past their tier's decision window now, by tier",
           [({"tier": t}, v) for t, v in m["pending_overdue_now"].items()])
    metric("aeroproof_pending_age_seconds_max", "gauge", "Age of the oldest pending action, by tier",
           [({"tier": t}, v) for t, v in m["pending_age_seconds_max"].items()])
    lat = m["decision_latency_seconds"]
    metric("aeroproof_decision_latency_seconds", "summary", "Seconds from proposal to human decision, by tier (MX-GV-001 §5 limit in _limit)",
           [s for t, d in lat.items() for s in (
               ({"tier": t, "quantile": "0.5"}, d["p50"]), ({"tier": t, "quantile": "0.95"}, d["p95"]))])
    # _sum/_count/_max as separate series (summary convention)
    for suffix, key in (("_sum", "sum"), ("_count", "count"), ("_max", "max"), ("_limit", "limit")):
        for t, d in lat.items():
            lines.append(f'aeroproof_decision_latency_seconds{suffix}{{tier="{t}"}} {d[key]}')
    v = m.get("verify")
    if v is not None:
        metric("aeroproof_audit_verified", "gauge", "1 if the named audit check passes, 0 if not",
               [({"check": k}, 1 if ok else 0) for k, ok in v.items() if ok is not None])
    if alerts is not None:
        metric("aeroproof_alerts_total", "counter", "Alert webhook deliveries, by outcome",
               [({"outcome": k}, n) for k, n in sorted(alerts.items())])
    return "\n".join(lines) + "\n"


# ---- structured request log ---------------------------------------------------
class RequestLogger:
    """Pure-ASGI middleware: one line per request. ``fmt`` = json | text | off."""

    def __init__(self, app, fmt: str | None = None, sink: Callable[[str], None] | None = None) -> None:
        self.app = app
        self.fmt = (fmt or os.getenv("AEROPROOF_LOG_FORMAT") or "json").lower()
        self.sink = sink or (lambda line: print(line, file=sys.stdout, flush=True))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.fmt == "off":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        status = {"code": 0}
        scope.setdefault("state", {})

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            ms = round((time.perf_counter() - start) * 1000, 2)
            route = scope.get("route")
            path = getattr(route, "path", None) or scope.get("path", "")
            rec = {"ts": now_iso(), "level": "info" if status["code"] < 500 else "error", "event": "http_request",
                   "method": scope.get("method"), "route": path, "path": scope.get("path"),
                   "status": status["code"], "duration_ms": ms,
                   "client": (scope.get("client") or ("", 0))[0]}
            aid = scope["state"].get("approver_id") if isinstance(scope.get("state"), dict) else None
            if aid:
                rec["approver_id"] = aid
            for key in ("run_id", "action_id"):
                val = (scope.get("path_params") or {}).get(key)
                if val:
                    rec[key] = val
            if self.fmt == "text":
                self.sink(f"{rec['ts']} {rec['method']} {rec['path']} {rec['status']} {ms}ms"
                          + (f" approver={aid}" if aid else ""))
            else:
                self.sink(json.dumps(rec, ensure_ascii=False))


# ---- alert webhook ----------------------------------------------------------------
class Alerter:
    """POST JSON alerts to a webhook. Never raises; counts outcomes for /metrics."""

    def __init__(self, url: str | None = None, token: str | None = None, timeout: float = 5.0,
                 poster: Callable[[dict], None] | None = None) -> None:
        self.url = url if url is not None else (os.getenv("AEROPROOF_ALERT_WEBHOOK") or None)
        self.token = token if token is not None else os.getenv("AEROPROOF_ALERT_TOKEN")
        self.timeout = timeout
        self._poster = poster
        self.counts: dict[str, int] = defaultdict(int)
        self._seen: set[str] = set()

    @property
    def enabled(self) -> bool:
        return bool(self.url) or self._poster is not None

    def _post(self, payload: dict) -> None:
        if self._poster is not None:
            self._poster(payload)
            return
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": "aeroproof-ai/alerter"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.url, data=data, method="POST", headers=headers)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            if r.status >= 300:
                raise RuntimeError(f"webhook returned {r.status}")

    def alert(self, kind: str, dedupe_key: str | None = None, **data: Any) -> bool:
        """Send one alert. ``dedupe_key`` suppresses repeats of the same condition for the
        life of the process (an overdue action is alerted once, not every sweep)."""
        if not self.enabled:
            self.counts["disabled"] += 1
            return False
        if dedupe_key and dedupe_key in self._seen:
            self.counts["deduplicated"] += 1
            return False
        payload = {"ts": now_iso(), "source": "aeroproof-ai", "kind": kind, **data}
        try:
            self._post(payload)
        except (urllib.error.URLError, RuntimeError, OSError, ValueError) as exc:
            self.counts["failed"] += 1
            self.last_error = str(exc)
            return False
        self.counts["sent"] += 1
        if dedupe_key:
            self._seen.add(dedupe_key)
        return True

    def overdue(self, actions) -> int:
        n = 0
        for a in actions:
            if self.alert("action_overdue", dedupe_key=f"overdue:{a.action_id}", action_id=a.action_id, run_id=a.run_id,
                          kind_of_action=a.kind, required_tier=a.required_tier, proposed_at=a.proposed_at,
                          limit_minutes=TIER_DECISION_MINUTES[a.required_tier], summary=a.summary):
                n += 1
        return n

    def verify_failed(self, reasons: dict[str, str]) -> bool:
        key = "verify:" + "|".join(f"{k}={v}" for k, v in sorted(reasons.items()))
        return self.alert("audit_verify_failed", dedupe_key=key, checks=reasons)
