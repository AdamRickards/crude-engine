# CRUDE Charter

Approved by Adam on 2 Jan 2027. Replaces the old autonomy charter.

**Merge:** The six existing clerks can open PRs; Architect merges any PR, engine files included, that passes the gate, with no human approval needed.

**Gate:**
- Offline CI (`scripts/ci_offline.sh`) is green.
- The converter conformance suite (`tests/test_converter_conformance.py`) is green.
- ATLAS captures replay forwards and backwards with no new fails versus main; the PR lists verifier before/after counts.
- A bug fix adds a known-bad regression fixture and a test that fails before the fix and passes after it.
- A failed, skipped or missing check means no merge. Use the PR template.

**Promote:** After a fix, take a fresh capture and semantically diff it against the buggy capture.
- Keep captures raw and local under `local/atlas/` (never on GitHub); disregard counter and timestamp drift during comparison without rewriting captures. Compare the issue's fields and anything it says must not change.
- When the changed fields are correct and the fresh capture replays both ways, promote it to gold and keep the bad-vs-good diff as a per-issue known-bad fixture.
- Out-of-scope movement is inconclusive, not a pass.

**Engine review:** Architect sends Adam a scheduled Engine review: daily when there were 3+ engine merges that week, else weekly.
- Each review lists every engine merge since the last one: issue, one-line change, proof (gate results and verifier delta), and revert command.
- Adam can revert any item or mark one for a retest.

**Waits for Adam's own words:** Anything public under his name beyond repo PRs/issues; devices' saved config/NVM; money; changes to this charter or the gates; PR #400 (never merge without him); adding a seventh clerk. Silence is no.

**Always:** No device identity (model names, hostnames, IPs, inventory counts, provenance) in public text. Public identity is AdamRickards only. No Co-authored-by. Use tested/untested and pass/fail language.

**Reverse:** Revert the change in a PR (`git revert <sha>`) and add the known-bad fixture.
