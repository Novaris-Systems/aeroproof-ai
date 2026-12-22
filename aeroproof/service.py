"""HTTP API over the workflow, gate, executors and audit log (M6).

A thin Starlette app. It adds no behaviour of its own: every endpoint
calls the same functions the CLI calls, so the gate's rules hold whether a
decision arrives from a terminal or from HTTP. Decisions require a
registry credential (M7): ``Authorization: Bearer <approver_id>:<secret>``;
the tier comes from the registry and the decision is HMAC-signed. This is
registry-backed shared-secret auth over HTTP — run it behind TLS; SSO and
key rotation remain on the gap list.

    python -m aeroproof serve --port 8080

    GET  /health                      liveness + audit chain status
    GET  /scenarios                   list scenario files
    POST /runs            {scenario_id}                          → run workflow
    GET  /runs/{run_id}/actions
    GET  /actions/pending [?run_id=]
    GET  /actions/{id}
    POST /actions/{id}/approve  {comment?}   Authorization: Bearer <approver_id>:<secret>
    POST /actions/{id}/reject   {comment?}   (tier comes from the registry; decision is HMAC-signed)
    POST /actions/{id}/execute  {operator}
    GET  /audit[?run_id=]
    GET  /audit/verify
    GET  /metrics                     Prometheus text exposition (M11); /metrics.json for the same as JSON

Observability (M11): every request is logged as one JSON line (AEROPROOF_LOG_FORMAT=json|text|off);
the overdue sweep and a periodic verification post alerts to AEROPROOF_ALERT_WEBHOOK when set.
"""

from __future__ import annotations

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

import asyncio
import contextlib
import os
from pathlib import Path

from starlette.responses import HTMLResponse

from . import __version__
from .approvals import ApprovalError, ApprovalGate
from .audit import AuditLog
from .config import get_settings
from .data import list_scenarios, load_scenario
from .executors import ExecutionError, SimulatedExecutor
from .identity import ApproverRegistry, IdentityError
from .observability import Alerter, RequestLogger, compute_metrics, render_prometheus
from .ops import RemoteAnchorSink, anchor as _anchor, anchor_if_changed, overdue_ids, sweep_overdue, verify_anchors, verify_remote_anchors, verify_signatures

STATIC_DIR = Path(__file__).parent / "static"


def _err(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def create_app(log: AuditLog | None = None, registry: ApproverRegistry | None = None,
               sweep_seconds: int = 60, anchor_seconds: int = 300, sink: RemoteAnchorSink | None = None,
               verify_seconds: int = 300, alerter: Alerter | None = None, log_format: str | None = None,
               log_sink=None) -> Starlette:
    log = log or AuditLog()
    gate = ApprovalGate(log)
    executor = SimulatedExecutor(log)
    registry = registry or ApproverRegistry()
    sink = sink or RemoteAnchorSink.from_env()
    alerter = alerter or Alerter()

    proxy_secret = os.getenv("AEROPROOF_PROXY_SECRET", "")

    def _credential(request: Request):
        """Two ways in, never a typed tier.

        1. Gateway identity (M10): the reverse proxy has authenticated the user and sets X-Forwarded-Email.
           Trusted only when the proxy also sends X-Aeroproof-Proxy-Secret matching AEROPROOF_PROXY_SECRET,
           so a client talking to the API directly cannot forge the header. Returns (approver, "sso").
        2. Registry credential (M7): Authorization: Bearer <approver_id>:<secret>. Returns (approver, "signed").
        """
        if proxy_secret and request.headers.get("x-aeroproof-proxy-secret", "") == proxy_secret:
            email = request.headers.get("x-forwarded-email", "")
            if email:
                if not registry.available:
                    raise IdentityError("no approver registry on the server")
                a = registry.by_email(email)
                request.state.approver_id = a.approver_id
                return a, "sso"
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            raise IdentityError("missing Authorization: Bearer <approver_id>:<secret>")
        token = auth[7:].strip()
        if ":" not in token:
            raise IdentityError("credential must be <approver_id>:<secret>")
        aid, secret = token.split(":", 1)
        registry.refresh()  # M9: a rotation/revocation made on the host takes effect without a restart
        if not registry.available:
            raise IdentityError("no approver registry on the server (python -m aeroproof approvers init)")
        a = registry.authenticate(aid, secret)
        request.state.approver_id = a.approver_id
        return a, "signed"

    async def ui(_: Request):
        return HTMLResponse((STATIC_DIR / "approver.html").read_text(encoding="utf-8"))

    async def whoami(request: Request):
        """What identity the API sees for this request — useful behind a gateway."""
        try:
            cred, how = _credential(request)
        except IdentityError as exc:
            return _err(401, str(exc))
        return JSONResponse({"approver_id": cred.approver_id, "name": cred.name, "tier": cred.tier,
                             "email": cred.email, "identity": how})

    async def health(_: Request):
        v = log.verify()
        ok_a, n_a, _ = verify_anchors(log)
        ok_s, n_s, n_u, _ = verify_signatures(log, registry)
        remote = None
        if sink is not None:
            ok_r, n_r, why_r = verify_remote_anchors(log, sink)
            remote = {"ok": ok_r, "anchors": n_r, "reason": why_r, "url": sink.base_url}
        return JSONResponse({"status": "ok", "version": __version__, "mode": "public prototype — simulated executors",
                             "registry": registry.available, "gateway_identity": bool(proxy_secret),
                             "audit": {"ok": v.ok and ok_a and ok_s and (remote is None or remote["ok"]), "records": v.total,
                                       "chained": v.chained, "head": v.head, "anchors": n_a,
                                       "signed_decisions": n_s, "unverified_decisions": n_u, "remote_anchors": remote}})

    async def scenarios(_: Request):
        out = []
        for p in list_scenarios():
            s = load_scenario(p)
            out.append({"scenario_id": s.scenario_id, "title": s.title, "path": str(p.name)})
        return JSONResponse(out)

    async def create_run(request: Request):
        from .workflow import run_scenario

        body = await request.json()
        sid = body.get("scenario_id")
        match = [p for p in list_scenarios() if load_scenario(p).scenario_id == sid]
        if not match:
            return _err(404, f"unknown scenario_id {sid!r}")
        res = run_scenario(load_scenario(match[0]), get_settings(), log, use_retrieval=body.get("use_retrieval", True))
        return JSONResponse({"run_id": res.run_id, "scenario_id": res.scenario_id, "classification": res.classification,
                             "warnings": res.warnings, "actions": [a.to_dict() for a in res.actions]}, status_code=201)

    async def run_actions(request: Request):
        rid = request.path_params["run_id"]
        acts = gate.for_run(rid)
        if not acts:
            return _err(404, f"no actions for run {rid}")
        return JSONResponse([a.to_dict() for a in acts])

    async def pending(request: Request):
        rid = request.query_params.get("run_id")
        flagged = overdue_ids(log)
        return JSONResponse([{**a.to_dict(), "overdue": a.overdue(), "overdue_flagged": a.action_id in flagged}
                             for a in gate.pending(run_id=rid)])

    async def overdue(_: Request):
        flagged = overdue_ids(log)
        return JSONResponse([a.to_dict() for a in gate.pending() if a.action_id in flagged])

    async def get_action(request: Request):
        a = gate.get(request.path_params["action_id"])
        if a is None:
            return _err(404, "unknown action")
        return JSONResponse({**a.to_dict(), "overdue": a.overdue(), "executed": executor.executed(a.action_id) is not None})

    def _decide(decision: str):
        async def fn(request: Request):
            try:
                cred, how = _credential(request)
            except IdentityError as exc:
                return _err(401, str(exc))
            body = await request.json() if await request.body() else {}
            try:
                a = gate.decide(request.path_params["action_id"], decision, cred.name, cred.tier,
                                str(body.get("comment", "")), credential=cred, identity=how)
            except ApprovalError as exc:
                return _err(409, str(exc))
            return JSONResponse(a.to_dict())

        return fn

    async def execute(request: Request):
        body = await request.json()
        try:
            r = executor.execute(request.path_params["action_id"], str(body.get("operator", "")))
        except ExecutionError as exc:
            return _err(409, str(exc))
        return JSONResponse(r.__dict__, status_code=200 if r.already_executed else 201)

    async def audit(request: Request):
        rid = request.query_params.get("run_id")
        rows = log.for_run(rid) if rid else list(log.read())
        return JSONResponse(rows)

    def _full_verify() -> dict:
        v = log.verify()
        ok_a, n_a, why_a = verify_anchors(log)
        ok_s, n_s, n_u, why_s = verify_signatures(log, registry)
        remote = None
        if sink is not None:
            ok_r, n_r, why_r = verify_remote_anchors(log, sink)
            remote = {"ok": ok_r, "count": n_r, "reason": why_r}
        ok = v.ok and ok_a and ok_s and (remote is None or remote["ok"])
        return {"ok": ok, "chain": v.__dict__, "anchors": {"ok": ok_a, "count": n_a, "reason": why_a},
                "remote_anchors": remote,
                "signatures": {"ok": ok_s, "signed": n_s, "unverified": n_u, "reason": why_s}}

    def _verify_flags(res: dict) -> dict:
        return {"chain": res["chain"]["ok"], "anchors": res["anchors"]["ok"], "signatures": res["signatures"]["ok"],
                "remote_anchors": res["remote_anchors"]["ok"] if res["remote_anchors"] else None}

    def _alert_if_broken(res: dict) -> None:
        if res["ok"]:
            return
        reasons = {}
        if not res["chain"]["ok"]:
            reasons["chain"] = res["chain"].get("reason") or "broken"
        if not res["anchors"]["ok"]:
            reasons["anchors"] = res["anchors"]["reason"]
        if not res["signatures"]["ok"]:
            reasons["signatures"] = res["signatures"]["reason"]
        if res["remote_anchors"] and not res["remote_anchors"]["ok"]:
            reasons["remote_anchors"] = res["remote_anchors"]["reason"]
        alerter.verify_failed(reasons)

    async def verify(_: Request):
        res = _full_verify()
        _alert_if_broken(res)
        return JSONResponse(res, status_code=200 if res["ok"] else 409)

    async def metrics_json(_: Request):
        return JSONResponse({**compute_metrics(log, verify=_verify_flags(_full_verify())), "alerts": dict(alerter.counts)})

    async def metrics(_: Request):
        m = compute_metrics(log, verify=_verify_flags(_full_verify()))
        return PlainTextResponse(render_prometheus(m, dict(alerter.counts)), media_type="text/plain; version=0.0.4; charset=utf-8")

    async def do_anchor(request: Request):
        try:
            _credential(request)
        except IdentityError as exc:
            return _err(401, str(exc))
        try:
            a = _anchor(log, sink=sink)
        except RuntimeError as exc:
            return _err(409, str(exc))
        return JSONResponse({**a.__dict__, "remote": sink is not None}, status_code=201)

    def _sweep() -> list:
        flagged = sweep_overdue(log)
        alerter.overdue(flagged)  # M11: one alert per newly overdue action; never raises
        return flagged

    async def do_sweep(_: Request):
        return JSONResponse([a.to_dict() for a in _sweep()])

    async def _sweeper():
        while True:
            await asyncio.sleep(sweep_seconds)
            with contextlib.suppress(Exception):
                _sweep()

    async def _verifier():
        while True:
            await asyncio.sleep(verify_seconds)
            with contextlib.suppress(Exception):
                _alert_if_broken(_full_verify())

    async def _anchorer():
        while True:
            await asyncio.sleep(anchor_seconds)
            with contextlib.suppress(Exception):
                anchor_if_changed(log, sink=sink)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        tasks = []
        if sweep_seconds > 0:
            tasks.append(asyncio.create_task(_sweeper()))
        if anchor_seconds > 0:
            tasks.append(asyncio.create_task(_anchorer()))
        if verify_seconds > 0:
            tasks.append(asyncio.create_task(_verifier()))
        yield
        for task in tasks:
            task.cancel()

    app = Starlette(lifespan=lifespan, routes=[
        Route("/", ui),
        Route("/health", health),
        Route("/whoami", whoami),
        Route("/scenarios", scenarios),
        Route("/runs", create_run, methods=["POST"]),
        Route("/runs/{run_id}/actions", run_actions),
        Route("/actions/pending", pending),
        Route("/actions/overdue", overdue),
        Route("/actions/sweep", do_sweep, methods=["POST"]),
        Route("/actions/{action_id}", get_action),
        Route("/actions/{action_id}/approve", _decide("approved"), methods=["POST"]),
        Route("/actions/{action_id}/reject", _decide("rejected"), methods=["POST"]),
        Route("/actions/{action_id}/execute", execute, methods=["POST"]),
        Route("/audit", audit),
        Route("/audit/verify", verify),
        Route("/audit/anchor", do_anchor, methods=["POST"]),
        Route("/metrics", metrics),
        Route("/metrics.json", metrics_json),
    ])
    app.state.alerter = alerter
    return RequestLogger(app, fmt=log_format, sink=log_sink)
