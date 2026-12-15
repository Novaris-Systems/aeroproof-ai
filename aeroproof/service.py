"""HTTP API over the workflow, gate, executors and audit log (M6).

A thin Starlette app. It adds no behaviour of its own: every endpoint
calls the same functions the CLI calls, so the gate's rules hold whether a
decision arrives from a terminal or from HTTP. Identity is still a typed
name and tier in the request body — the API makes the *shape* of a
service real, not its security. Authentication is the first item in the
gap list and is deliberately absent here rather than faked.

    python -m aeroproof serve --port 8080

    GET  /health                      liveness + audit chain status
    GET  /scenarios                   list scenario files
    POST /runs            {scenario_id}                          → run workflow
    GET  /runs/{run_id}/actions
    GET  /actions/pending [?run_id=]
    GET  /actions/{id}
    POST /actions/{id}/approve  {approver, tier, comment?}
    POST /actions/{id}/reject   {approver, tier, comment?}
    POST /actions/{id}/execute  {operator}
    GET  /audit[?run_id=]
    GET  /audit/verify
"""

from __future__ import annotations

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import __version__
from .approvals import ApprovalError, ApprovalGate
from .audit import AuditLog
from .config import get_settings
from .data import list_scenarios, load_scenario
from .executors import ExecutionError, SimulatedExecutor


def _err(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def create_app(log: AuditLog | None = None) -> Starlette:
    log = log or AuditLog()
    gate = ApprovalGate(log)
    executor = SimulatedExecutor(log)

    async def health(_: Request):
        v = log.verify()
        return JSONResponse({"status": "ok", "version": __version__, "mode": "public prototype — simulated executors",
                             "audit": {"ok": v.ok, "records": v.total, "chained": v.chained, "head": v.head}})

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
        return JSONResponse([{**a.to_dict(), "overdue": a.overdue()} for a in gate.pending(run_id=rid)])

    async def get_action(request: Request):
        a = gate.get(request.path_params["action_id"])
        if a is None:
            return _err(404, "unknown action")
        return JSONResponse({**a.to_dict(), "overdue": a.overdue(), "executed": executor.executed(a.action_id) is not None})

    def _decide(decision: str):
        async def fn(request: Request):
            body = await request.json()
            try:
                tier = int(body.get("tier"))
            except (TypeError, ValueError):
                return _err(422, "tier must be an integer 0-3")
            try:
                a = gate.decide(request.path_params["action_id"], decision, str(body.get("approver", "")), tier,
                                str(body.get("comment", "")))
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

    async def verify(_: Request):
        v = log.verify()
        return JSONResponse(v.__dict__, status_code=200 if v.ok else 409)

    return Starlette(routes=[
        Route("/health", health),
        Route("/scenarios", scenarios),
        Route("/runs", create_run, methods=["POST"]),
        Route("/runs/{run_id}/actions", run_actions),
        Route("/actions/pending", pending),
        Route("/actions/{action_id}", get_action),
        Route("/actions/{action_id}/approve", _decide("approved"), methods=["POST"]),
        Route("/actions/{action_id}/reject", _decide("rejected"), methods=["POST"]),
        Route("/actions/{action_id}/execute", execute, methods=["POST"]),
        Route("/audit", audit),
        Route("/audit/verify", verify),
    ])
