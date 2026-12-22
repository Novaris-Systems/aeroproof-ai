"""Command-line interface.

    python -m aeroproof ingest            # build the index from data/knowledge_base
    python -m aeroproof search "<query>"  # show top-k chunks with scores
    python -m aeroproof ask "<question>"  # retrieve + answer + trace
    python -m aeroproof status            # what is indexed, which backends are active
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .config import get_settings


def _cmd_ingest(args: argparse.Namespace) -> int:
    from .ingest import ingest

    report = ingest(get_settings())
    print(f"Indexed {report.documents} documents / {report.chunks} chunks")
    print(f"Embedder: {report.embedder}   DB: {report.db_path}")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from .store import ChunkStore

    s = get_settings()
    print(f"Knowledge base : {s.knowledge_base_dir}")
    print(f"Index          : {s.db_path} ({'present' if s.db_path.exists() else 'missing — run ingest'})")
    print(f"Embedder       : {s.embedder}")
    print(f"LLM            : {s.llm}" + (f" ({s.anthropic_model})" if s.llm == "anthropic" else " (extractive, no key needed)"))
    if s.db_path.exists():
        store = ChunkStore(s.db_path)
        for doc_id, source, title, n in store.list_documents():
            print(f"  - {doc_id:<34} {n:>3} chunks  {title}")
        store.close()
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    from .retrieve import Retriever

    r = Retriever(get_settings())
    try:
        hits = r.search(args.query, top_k=args.top_k)
    finally:
        r.close()
    if not hits:
        print("No passages above the minimum score.")
        return 1
    for i, h in enumerate(hits, start=1):
        c = h.chunk
        print(f"[S{i}] score={h.score:.3f}  {c.title} › {c.heading}  ({c.chunk_id})")
        preview = c.text.strip().replace("\n", " ")
        print(f"      {preview[:220]}{'…' if len(preview) > 220 else ''}")
    return 0


def _cmd_ask(args: argparse.Namespace) -> int:
    from .rag import ask, save_trace

    trace = ask(args.question, get_settings(), top_k=args.top_k)
    print(trace.answer)
    print()
    print("Sources:")
    for ref in trace.retrieved:
        flag = "" if ref.label in trace.citations_used else "  (retrieved, not cited)"
        print(f"  [{ref.label}] {ref.title} › {ref.heading}  score={ref.score}{flag}")
    if args.trace_dir:
        path = save_trace(trace, Path(args.trace_dir))
        print(f"\nTrace written: {path}")
    return 0


def _audit_log(args: argparse.Namespace):
    from .audit import AuditLog, DEFAULT_AUDIT_PATH

    return AuditLog(Path(args.audit) if getattr(args, "audit", None) else DEFAULT_AUDIT_PATH)


def _print_action(a, show_details: bool = False) -> None:
    flag = "  ⚠ OVERDUE" if a.overdue() else ""
    esc = "  (escalated)" if a.escalated else ""
    print(f"{a.action_id}  [{a.status.upper():8}]  Tier {a.required_tier} — {a.approver_role}{esc}{flag}")
    print(f"    {a.kind}: {a.summary}")
    print(f"    basis: {', '.join(a.policy_basis)}")
    print(f"    why:   {a.reason}")
    if a.evidence_chunk_ids:
        print(f"    evidence: {', '.join(a.evidence_chunk_ids)}")
    if a.status != "pending":
        print(f"    decided: {a.decided_at} by {a.approver} (Tier {a.approver_tier}) — {a.comment or ''}")
    if show_details and a.details:
        import json as _json

        print("    details: " + _json.dumps(a.details, ensure_ascii=False))


def _cmd_run(args: argparse.Namespace) -> int:
    from .data import load_scenario
    from .workflow import run_scenario

    scenario = load_scenario(Path(args.scenario))
    result = run_scenario(scenario, get_settings(), _audit_log(args), use_retrieval=not args.no_retrieval)
    c = result.classification
    print(f"Run {result.run_id} — {scenario.scenario_id}: {scenario.title}")
    print(f"Classification: {c['disruption_type']}"
          + (f" Band {c['delay_band']} ({c['band_reason']})" if c["delay_band"] else "")
          + f"; cause {c['cause_category']} "
          + ("within" if c["within_carrier_control"] else "outside" if c["within_carrier_control"] is False else "under investigation —")
          + " carrier control")
    print(f"Passengers in extract: {len(result.passengers)}   Options evaluated: {len(result.options)}")
    for w in result.warnings:
        print(f"  note: {w}")
    print(f"\n{len(result.actions)} recommendation(s) pending human approval:\n")
    for a in result.actions:
        _print_action(a, show_details=args.details)
        print()
    print("Nothing has been executed. Approve or reject with:")
    print(f"  python -m aeroproof approve <action_id> --approver \"<name>\" --tier <n> [--comment \"...\"]")
    return 0


def _cmd_pending(args: argparse.Namespace) -> int:
    from .approvals import ApprovalGate

    items = ApprovalGate(_audit_log(args)).pending(run_id=args.run)
    if not items:
        print("No pending actions.")
        return 0
    for a in items:
        _print_action(a, show_details=args.details)
        print()
    return 0


def _cmd_decide(decision: str):
    def fn(args: argparse.Namespace) -> int:
        from .approvals import ApprovalError, ApprovalGate

        from .identity import ApproverRegistry, IdentityError

        credential = None
        try:
            if getattr(args, "as_id", None):
                secret = args.secret or os.getenv("AEROPROOF_APPROVER_SECRET", "")
                credential = ApproverRegistry().authenticate(args.as_id, secret)
            elif args.approver is None or args.tier is None:
                print("error: give --as <approver-id> (registry) or both --approver and --tier (unverified)", file=sys.stderr)
                return 2
            a = ApprovalGate(_audit_log(args)).decide(args.action_id, decision, args.approver or "", args.tier or 0,
                                                      args.comment or "", credential=credential)
        except IdentityError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 7
        except ApprovalError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 3
        _print_action(a)
        print("    identity: " + ("signed (registry)" if credential else "unverified (typed tier)"))
        return 0

    return fn


def _cmd_approvers(args: argparse.Namespace) -> int:
    from .identity import ApproverRegistry, IdentityError, _registry_path

    path = Path(args.path) if args.path else _registry_path()
    if args.sub == "init":
        try:
            ApproverRegistry.write_template(path, overwrite=args.force)
        except IdentityError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"Wrote approver registry template with fresh secrets: {path}")
        print("Keep it out of git. Edit names/tiers; share each secret only with its approver.")
        return 0
    reg = ApproverRegistry(path)
    if not reg.available:
        print(f"No registry at {path}. Create one: python -m aeroproof approvers init")
        return 1
    try:
        if args.sub == "rotate":
            from datetime import timedelta
            key = reg.rotate(args.id, grace=timedelta(hours=args.grace_hours))
            print(f"New key {key.kid} for {args.id} (shown once; give it to the approver):\n  {key.secret}")
            print(f"Previously active keys expire in {args.grace_hours} h; decisions they signed stay valid.")
            return 0
        if args.sub == "revoke":
            key = reg.revoke(args.id, args.key)
            print(f"Revoked key {key.kid} for {args.id} at {key.revoked}. Decisions it signed before then stay valid.")
            return 0
    except IdentityError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    from .identity import _now
    now = _now()
    for aid in reg.ids():
        name, tier = reg._names[aid]
        keys = ", ".join(f"{k.kid}:{k.status_at(now)}" + (f" until {k.expires[:16]}" if k.expires and k.status_at(now) == "active" else "")
                         for k in reg.keys(aid))
        print(f"  {aid:<10} Tier {tier}  {name:<24} keys: {keys}")
    return 0


def _cmd_overdue(args: argparse.Namespace) -> int:
    from .ops import sweep_overdue

    flagged = sweep_overdue(_audit_log(args))
    if not flagged:
        print("No newly overdue actions.")
        return 0
    for a in flagged:
        print(f"OVERDUE  {a.action_id}  Tier {a.required_tier} ({a.approver_role})  proposed {a.proposed_at}")
    return 0


def _cmd_anchor(args: argparse.Namespace) -> int:
    from .ops import RemoteAnchorSink, anchor

    sink = RemoteAnchorSink.from_env()
    try:
        a = anchor(_audit_log(args), Path(args.anchors) if args.anchors else None, sink=sink)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 6
    print(f"anchored seq {a.seq} head {a.head} at {a.ts}")
    if sink:
        print(f"stored in anchor store {sink.base_url}")
    else:
        print("No AEROPROOF_ANCHOR_URL set: copy this line somewhere the log writer cannot change (ticket, email, WORM bucket).")
    return 0


def _cmd_auth_gateway(args: argparse.Namespace) -> int:
    from .auth_gateway import DEFAULT_USERS_PATH, GatewayUsers, serve
    from .identity import ApproverRegistry

    path = Path(args.path) if args.path else DEFAULT_USERS_PATH
    if args.sub == "init":
        reg = ApproverRegistry()
        emails = {a.email: a.name for a in (reg.get(i) for i in reg.ids()) if a.email} if reg.available else {}
        if not emails:
            print("error: registry has no approvers with emails; run 'approvers init' first", file=sys.stderr)
            return 2
        try:
            plain = GatewayUsers.write_template(path, emails, overwrite=args.force)
        except FileExistsError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"Wrote mock gateway users: {path}")
        print("Passwords (shown once; dev/CI only):")
        for e, pw in plain.items():
            print(f"  {e:<28} {pw}")
        return 0
    server = serve(args.host, args.port, path)
    print(f"mock auth gateway on http://{args.host}:{args.port}  (GET /verify with Basic auth → X-Forwarded-* headers)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def _cmd_anchor_server(args: argparse.Namespace) -> int:
    from .anchor_server import serve

    server = serve(args.host, args.port, Path(args.path) if args.path else None)
    print(f"anchor store listening on http://{args.host}:{args.port}  (append-only; PUT /anchors/<seq>, GET /anchors)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    import json as _json

    log = _audit_log(args)
    rows = log.for_run(args.run) if args.run else list(log.read())
    if not rows:
        print("Audit log is empty." if not args.run else f"No events for run {args.run}.")
        return 0
    for r in rows:
        if args.json:
            print(_json.dumps(r, ensure_ascii=False))
        else:
            rest = {k: v for k, v in r.items() if k not in {"ts", "event", "run_id"}}
            short = ", ".join(f"{k}={v}" for k, v in list(rest.items())[:4])
            print(f"{r['ts']}  {r.get('run_id', ''):<24} {r['event']:<28} {short[:140]}")
    return 0


def _cmd_execute(args: argparse.Namespace) -> int:
    from .executors import ExecutionError, SimulatedExecutor

    try:
        r = SimulatedExecutor(_audit_log(args)).execute(args.action_id, args.operator)
    except ExecutionError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 5
    tag = "already executed — returning first result (idempotent)" if r.already_executed else "executed (simulated)"
    print(f"{r.action_id}  {tag}")
    print(f"    system: {r.system}   key: {r.idempotency_key}   at: {r.executed_at}   operator: {r.operator}")
    print(f"    response: {r.response}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from .identity import ApproverRegistry
    from .ops import RemoteAnchorSink, verify_anchors, verify_remote_anchors, verify_signatures

    log = _audit_log(args)
    v = log.verify()
    print(f"chain      {'OK' if v.ok else 'BROKEN'}: {v.reason}")
    print(f"           records: {v.total}   chained: {v.chained}   unchained: {v.unchained}   head: {v.head[:16]}…")
    if not v.ok:
        print(f"           first break at seq {v.first_break}")
    ok_a, n_a, why_a = verify_anchors(log, Path(args.anchors) if args.anchors else None)
    print(f"anchors    {'OK' if ok_a else 'BROKEN'}: {why_a}")
    ok_r = True
    sink = RemoteAnchorSink.from_env()
    if sink is not None:
        ok_r, n_r, why_r = verify_remote_anchors(log, sink)
        print(f"remote     {'OK' if ok_r else 'BROKEN'}: {why_r} ({sink.base_url})")
    ok_s, n_s, n_u, why_s = verify_signatures(log, ApproverRegistry())
    print(f"signatures {'OK' if ok_s else 'BROKEN'}: {why_s}")
    return 0 if (v.ok and ok_a and ok_r and ok_s) else 6


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .service import create_app

    # M11: the app writes one structured line per request; uvicorn's own access log is off to avoid duplicates
    uvicorn.run(create_app(_audit_log(args)), host=args.host, port=args.port, log_level="info", access_log=False)
    return 0


def _cmd_metrics(args: argparse.Namespace) -> int:
    import json as _json

    from .observability import compute_metrics, render_prometheus

    m = compute_metrics(_audit_log(args))
    print(_json.dumps(m, indent=2) if args.json else render_prometheus(m), end="" if not args.json else "\n")
    return 0


def _cmd_scenarios(args: argparse.Namespace) -> int:
    from .data import list_scenarios, load_scenario

    for p in list_scenarios():
        s = load_scenario(p)
        print(f"{s.scenario_id}  {p}  — {s.title}")
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    from .evaluate import RESULTS_DIR, render_markdown, run_all, write_results

    from dataclasses import replace

    settings = get_settings()
    overrides = {k: v for k, v in (("llm", args.llm), ("embedder", args.embedder)) if v}
    if overrides:
        settings = replace(settings, **overrides)
    report = run_all(settings)
    print(render_markdown(report))
    if not args.no_write:
        js, md = write_results(report, Path(args.out) if args.out else RESULTS_DIR)
        print(f"Written: {md}\n         {js}")
    worst = min((s.pass_rate for s in report.suites if not s.skipped), default=1.0)
    return 0 if worst >= args.fail_under else 4


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aeroproof", description="AeroProof AI — governed enterprise-agent prototype")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("ingest", help="build the index from the knowledge base").set_defaults(fn=_cmd_ingest)
    sub.add_parser("status", help="show index and backend status").set_defaults(fn=_cmd_status)

    p = sub.add_parser("search", help="retrieve top-k chunks for a query")
    p.add_argument("query")
    p.add_argument("--top-k", type=int, default=None)
    p.set_defaults(fn=_cmd_search)

    p = sub.add_parser("ask", help="retrieve, answer, and emit a trace")
    p.add_argument("question")
    p.add_argument("--top-k", type=int, default=None)
    p.add_argument("--trace-dir", default=None, help="directory to write the JSON trace into")
    p.set_defaults(fn=_cmd_ask)

    # ---- M2: workflow + approval gate ----
    sub.add_parser("scenarios", help="list disruption scenarios").set_defaults(fn=_cmd_scenarios)

    p = sub.add_parser("run", help="run the disruption workflow on a scenario; recommendations go to the approval gate")
    p.add_argument("scenario", help="path to a scenario JSON (see: python -m aeroproof scenarios)")
    p.add_argument("--no-retrieval", action="store_true", help="skip RAG evidence gathering")
    p.add_argument("--details", action="store_true", help="print action details")
    p.add_argument("--audit", default=None, help="audit log path (default .aeroproof/audit.jsonl)")
    p.set_defaults(fn=_cmd_run)

    p = sub.add_parser("pending", help="list actions awaiting human decision")
    p.add_argument("--run", default=None)
    p.add_argument("--details", action="store_true")
    p.add_argument("--audit", default=None)
    p.set_defaults(fn=_cmd_pending)

    for name, decision in (("approve", "approved"), ("reject", "rejected")):
        p = sub.add_parser(name, help=f"{name} a pending action as a human approver")
        p.add_argument("action_id")
        p.add_argument("--as", dest="as_id", default=None, help="approver id from the registry (signed decision; tier comes from the registry)")
        p.add_argument("--secret", default=None, help="approver secret (or set AEROPROOF_APPROVER_SECRET)")
        p.add_argument("--approver", default=None, help="UNVERIFIED mode: your name (recorded as identity=unverified)")
        p.add_argument("--tier", type=int, choices=[0, 1, 2, 3], default=None, help="UNVERIFIED mode: your tier")
        p.add_argument("--comment", default="")
        p.add_argument("--audit", default=None)
        p.set_defaults(fn=_cmd_decide(decision))

    # ---- M3: evaluation ----
    p = sub.add_parser("eval", help="run retrieval, grounding, policy-consistency, workflow and injection evaluations")
    p.add_argument("--out", default=None, help="results directory (default evals/results)")
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--llm", choices=["none", "anthropic"], default=None,
                   help="override AEROPROOF_LLM for this run; 'anthropic' needs ANTHROPIC_API_KEY and writes latest-anthropic.*")
    p.add_argument("--embedder", choices=["tfidf", "voyage"], default=None,
                   help="override AEROPROOF_EMBEDDER for this run (the index must have been built with the same embedder)")
    p.add_argument("--fail-under", type=float, default=0.0, help="exit 4 if any suite's pass rate is below this (0..1)")
    p.set_defaults(fn=_cmd_eval)

    # ---- M6: execution layer ----
    p = sub.add_parser("execute", help="run the simulated executor for an APPROVED action (refused otherwise)")
    p.add_argument("action_id")
    p.add_argument("--operator", required=True, help="who is triggering execution (recorded)")
    p.add_argument("--audit", default=None)
    p.set_defaults(fn=_cmd_execute)

    p = sub.add_parser("metrics", help="operational metrics derived from the audit log (Prometheus text, or --json)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--audit", default=None)
    p.set_defaults(fn=_cmd_metrics)

    p = sub.add_parser("verify", help="verify the audit log: hash chain, anchors, decision signatures")
    p.add_argument("--audit", default=None)
    p.add_argument("--anchors", default=None)
    p.set_defaults(fn=_cmd_verify)

    # ---- M7: identity + operations ----
    p = sub.add_parser("approvers", help="manage the approver registry (init | list | rotate | revoke)")
    p.add_argument("sub", choices=["init", "list", "rotate", "revoke"])
    p.add_argument("id", nargs="?", default=None, help="approver id (rotate / revoke)")
    p.add_argument("--key", default=None, help="key id to revoke (revoke)")
    p.add_argument("--grace-hours", type=float, default=24.0, help="rotate: hours until the old key expires (0 = at once)")
    p.add_argument("--path", default=None)
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=_cmd_approvers)

    p = sub.add_parser("overdue", help="flag pending actions past their tier's decision time limit (MX-GV-001 §5)")
    p.add_argument("--audit", default=None)
    p.set_defaults(fn=_cmd_overdue)

    p = sub.add_parser("anchor", help="record the audit chain head outside the log (and in the anchor store if AEROPROOF_ANCHOR_URL is set)")
    p.add_argument("--audit", default=None)
    p.add_argument("--anchors", default=None)
    p.set_defaults(fn=_cmd_anchor)

    p = sub.add_parser("auth-gateway", help="mock forward-auth gateway for dev/CI (init | serve)")
    p.add_argument("sub", choices=["init", "serve"])
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8091)
    p.add_argument("--path", default=None, help="users file (default .aeroproof/gateway-users.json)")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=_cmd_auth_gateway)

    p = sub.add_parser("anchor-server", help="run the append-only anchor store (separate process/container)")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--path", default=None, help="store file (default .aeroproof/anchor-store.jsonl)")
    p.set_defaults(fn=_cmd_anchor_server)

    p = sub.add_parser("serve", help="run the HTTP API (requires uvicorn + starlette)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--audit", default=None)
    p.set_defaults(fn=_cmd_serve)

    p = sub.add_parser("audit", help="print the append-only audit log")
    p.add_argument("--run", default=None)
    p.add_argument("--json", action="store_true")
    p.add_argument("--audit", default=None)
    p.set_defaults(fn=_cmd_audit)

    args = parser.parse_args(argv)
    try:
        return int(args.fn(args))
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:  # output piped into head/less and closed early
        return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
