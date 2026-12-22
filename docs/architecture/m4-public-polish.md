# M4 — Public-Facing Polish

**Status:** implemented. No behaviour change to M1–M3; one addition to the harness output (a badge file).

## What M4 claims, precisely

The repository front page now shows, without opening a file, (a) whether CI is green, (b) the current evaluation pass rate, (c) how the parts fit together, and (d) what a run → approve → audit session looks like. Everything shown is generated from the repository's own output, so it cannot silently drift from the code.

| Item | Where | How it stays honest |
|---|---|---|
| CI badge | README, top | GitHub's own workflow badge for `ci.yml` on `main` |
| Evaluation badge | README, top | shields.io *endpoint* badge reading `evals/results/badge-eval.json`, which `python -m aeroproof eval` writes next to `latest.md`. The number on the badge is the number in the committed results; nobody types it. |
| Python / "no API keys" badges | README, top | static; they restate `ci.yml` and `requirements.txt` |
| Architecture diagram | README §Architecture, `docs/architecture/overview.mmd`, `aeroproof-architecture.svg` | Mermaid source is the single artefact; GitHub renders it inline, the SVG is for viewers that do not (`mmdc -i overview.mmd -o aeroproof-architecture.svg -b white`) |
| Demo | README §Demo, `scripts/demo.sh`, `scripts/render_demo.py`, `docs/demo/transcript.md`, `docs/demo/aeroproof-demo.gif` | `demo.sh` runs the real CLI against a temporary audit log; `render_demo.py` captures its stdout and draws the GIF frame by frame from that text. No screen recorder, no hand-typed frames. Re-run after any behaviour change. |
| CONTRIBUTING.md | repo root | ground rules (synthetic only, no keys, nothing executed, policy text canonical), the branch → test → eval → PR workflow, and a table of how to add a question, scenario, rule, document or alias |

## Design decisions

1. **Generated over typed.** The badge JSON and the demo artefacts are outputs of the code, committed alongside it, for the same reason the results table is: a reader of the repo page should see the state of the code, not a claim about it.
2. **Mermaid in the README, SVG beside it.** A diagram that lives as text can be reviewed in a diff. The SVG is a convenience render, regenerated with the same command.
3. **A terminal-styled GIF drawn from text, not a recording.** Recording tools are not part of the project's dependency set and recordings cannot be diffed or regenerated in CI. Pillow is already available wherever scikit-learn is. The GIF is 54 frames at 1047×664, about 2.9 MB.
4. **No licence added.** Choosing a licence is the owner's decision; CONTRIBUTING.md states the default (all rights reserved) until one is chosen.

## What M4 does not change

Retrieval, workflow, gate and harness behaviour are untouched. `python -m pytest -q` and `python -m aeroproof eval --fail-under 0.9` pass as before (the harness test now also checks the badge file).

## Next

**M5 — Anthropic-path verification.** Run `python -m aeroproof eval` with `AEROPROOF_LLM=anthropic` on a machine with a key, commit the output as `evals/results/<date>-anthropic.md`, and update the M1 note's "wired, not verified" line. Expected outcome: the N02 out-of-scope case is declined by the refusal rule in the system prompt; grounding metrics on the 25 in-scope questions are the first measurement of the LLM path. This needs a credential and therefore cannot be done by an unattended agent; it is the owner's step.
