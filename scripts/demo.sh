#!/usr/bin/env bash
# AeroProof AI — scripted demo: run → approve / reject → audit.
#
# Runs offline (TF-IDF, extractive, no API keys) against a throw-away audit
# log so your real .aeroproof/audit.jsonl is untouched. Nothing is executed
# at any tier; "approved" means a human said yes, recorded in the log.
#
#   bash scripts/demo.sh            # prints the session
#   bash scripts/demo.sh --quiet    # same, without the banner comments
set -euo pipefail
cd "$(dirname "$0")/.."

AUDIT="$(mktemp -t aeroproof-demo-XXXXXX).jsonl"
trap 'rm -f "$AUDIT"' EXIT
QUIET="${1:-}"

say()  { [[ "$QUIET" == "--quiet" ]] || printf '\n# %s\n' "$*"; }
show() { printf '$ %s\n' "$*"; }   # the command as a reader would type it (audit path omitted)

say "1. Build the index over the synthetic Meridian Air knowledge base"
show python -m aeroproof ingest
python -m aeroproof ingest

say "2. Run a disruption scenario through the 8-step workflow"
show python -m aeroproof run data/scenarios/scn-001-mx205-tech-cancellation.json
OUT="$(python -m aeroproof run data/scenarios/scn-001-mx205-tech-cancellation.json --audit "$AUDIT")"
printf '%s\n' "$OUT"
RUN_ID="$(printf '%s\n' "$OUT" | awk 'NR==1 {print $2}')"

say "3. A human with the required tier approves the compensation (A04) and holds the notification (A07)"
show python -m aeroproof approve "$RUN_ID-A04" --approver '"Duty Manager"' --tier 2 --comment '"agreed"'
python -m aeroproof approve "$RUN_ID-A04" --approver "Duty Manager" --tier 2 --comment "agreed" --audit "$AUDIT"
show python -m aeroproof reject "$RUN_ID-A07" --approver '"Duty Manager"' --tier 2 --comment '"hold until cause wording confirmed"'
python -m aeroproof reject "$RUN_ID-A07" --approver "Duty Manager" --tier 2 --comment "hold until cause wording confirmed" --audit "$AUDIT"

say "4. The gate refuses an approver below the action's tier (exit code 3)"
show python -m aeroproof approve "$RUN_ID-A02" --approver '"Agent"' --tier 1
set +e
python -m aeroproof approve "$RUN_ID-A02" --approver "Agent" --tier 1 --audit "$AUDIT"
echo "exit code: $?"
set -e

say "5. The append-only audit log is the system of record"
show python -m aeroproof audit --run "$RUN_ID"
python -m aeroproof audit --run "$RUN_ID" --audit "$AUDIT"
