# Known-bad fixtures

One JSON file per issue and field: `issue-<n>-<short-name>.json`. Store only the issue's own field difference, never a whole raw capture.

```json
{
  "format": "crude-known-bad-diff/1",
  "issue": 422,
  "capture_id": "atlas-example__get_example__snmp__baseline_read",
  "protocol": "snmp",
  "field": "example_attribute",
  "oid": "1.3.6.1.2.1.1.0",
  "recorded": "00",
  "device": {
    "value": 1,
    "type": "SnmpSecurityModel"
  },
  "verdict": {
    "result": "fail",
    "failure": "silent",
    "gate": 3,
    "reason": "The wrong value was recorded without raising an error."
  },
  "gold_counterpart": null
}
```

| Key | Meaning |
|---|---|
| `issue` | GitHub issue number. |
| `capture_id` | ID of the buggy capture. Keep that capture unchanged locally. |
| `protocol` | `snmp`, `ssh` or `mops`. |
| `field`, `oid` | Affected field and its SNMP OID. Set `oid` to `null` when there is none. |
| `recorded` | Bad value recorded in the capture. |
| `device.value`, `device.type` | Value the device sent, and its original type. Preserve JSON types. |
| `verdict.result` | TTCN-3 verdict of the original bug: `pass`, `fail`, `inconc`, `error` or `none`. |
| `verdict.failure` | For `fail`: `signalled` if an error was raised, otherwise `silent`. Otherwise `null`. |
| `verdict.gate`, `verdict.reason` | Gate where the bug occurred (1, 2 or 3) and its cause. |
| `gold_counterpart` | `null` until a fresh capture is proven; then the ID of the promoted gold capture. |

Each fixture has an automated regression test that loads it. The test fails on the code before the fix and passes after it. Use additional protocol-specific keys only for the minimum extra data the test needs.

After merging, take a fresh capture. Captures stay raw and local under `local/atlas/` and never go to GitHub; tests that need them skip when they are absent. Disregard counter, uptime and timestamp drift during comparison without rewriting captures. Compare the issue's fields and the fields it says must not change. Promote the fresh capture to gold only if the fix is proven and it replays forwards and backwards; then update the fixture with the confirmed difference and the gold capture ID. Anything else that moves makes the result `inconc`.

Fixtures are public. They must not contain device identity (model names, hostnames, pool labels, IPs, inventory counts, provenance) or credentials.

## Existing #422 fixture

The #422 fixture predates this generic form. It uses `device.pysnmp_type` for the device type and `verdict.kind: "signalled_reject"` for its verdict. Its `gold_counterpart` is an object pointing to the local gold capture. `tests/test_snmp_integer_tc_reads.py` loads only the #422 fixture.
