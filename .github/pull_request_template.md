## Proof of bug

Issue: #
🔻 **HERE:** Known-bad fixture: `tests/fixtures/known_bad/…` — recorded `…`; device sent `…`. (Write N/A if not a bug fix.)

## Fix

<!-- What changed and why. -->

## Expected outcome

<!-- What should change, and what must stay the same. -->

## Observed outcome

- Tests: … passed, … failed, … skipped
- Verifier, main → PR: forward … fails → … fails; backward … fails → … fails; new fails: …
- Verdict: pass / fail / inconc

## Gate

- [ ] Offline CI (`scripts/ci_offline.sh`) green
- [ ] Converter conformance suite green
- [ ] ATLAS replay forwards and backwards: no new fails versus main
- [ ] Bug fix: known-bad fixture and regression test fail before the fix and pass after it (or N/A)
- [ ] Doesn't need Adam's approval, or Adam approved in his own words
- [ ] No device identity; public identity AdamRickards only; no Co-authored-by
