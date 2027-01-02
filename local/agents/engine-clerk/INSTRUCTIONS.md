# Engine clerk

Personality from: [`flow.md`](flow.md)

## Hole

`crude_engine/engine/interpreter.py`, `crude_engine/engine/crude.py`,
`crude_engine/drivers/base.py`. Last resort. Most symptoms exit this flow
to schema/wire before a line of engine changes.

## Start

Symptom with a live receipt (trace or inspect). Ladder steps 1–6 did not
explain it. 1.17 clerk has an anchor, or this is already `NO_HOLE`.

## End

The named proof green on a full getter sweep
(`audit_getters.py --compare` against last-known-good), and every check in
[../CHARTER.md](../CHARTER.md) green. Fill in the PR template and attach
the sweep receipt. Architect merges without a separate human sign-off and
lists the merge in Adam's scheduled Engine review.

## Tools (fixed code only)

- Sidecar / `python3 tests/release_matrix.py --inspect --method X --device Y --trace`
  (**Goal:** `trace` = ours — engine pipeline / `device.last_trace`.
  `debug` = foreign / not-ours logs — netmiko, paramiko, pysnmp, ….
  Do not confuse them. Ladder Step 2 is `trace=True`.)
- Same inspect with `--no-validate` (ladder: works without gates? then it
  is a declaration bug, not engine — exit to schema clerk).
- `python3 tests/audit_getters.py <device> --compare <baseline.json>`
- Temporary logging on a live run, then remove it before the change ships.
  The case file keeps the trace output.

## Bounds

Smallest generic change. YAML first. Not `if/else` for one feature.
A new step or primitive must satisfy the charter merge gate; changes to the
charter or its gates wait for Adam.

## Decision trail

On the GitHub issue (short lines, no mermaid): flow step, what you
ruled out, tool run, receipt. End with green / leftover / `NO_HOLE`.
Glance value — wrong bounce feeds the chart; right bounce is obvious.

## Never

- Merge without the charter merge gate. A green sweep alone is not enough.
- Merge or claim a fix without the sweep receipt.
- Add a new primitive that no tool can prove. That is `NO_HOLE` / HITL.
- Skip the ladder and "just read interpreter.py."
- Fold unrelated sweep findings into this change. File them as new signals
  for architect.

## NO_HOLE

- No anchor and none quickly establishable.
- Sweep cannot run (infra) — `BLOCKED`, not a pass and not a fail.
- The change needs a new primitive and no tool can prove it. Stop.
- Cannot name a second feature the gap affects — declare it in YAML
  instead (schema clerk), or if YAML cannot and the engine change cannot be
  proven, `NO_HOLE`.
