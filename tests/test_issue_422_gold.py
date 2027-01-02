"""#422 gold promotion: fresh SNMP captures taken after the INTEGER TC fix (#428).

Captures stay local and unscrubbed under local/atlas/captures/gold/issue-422/
(gitignored, never on GitHub). Tests that read them skip when they are absent,
so public CI passes without them. The public known-bad fixture holds only the
issue-scoped field diff.
"""

import json
import os

import pytest

from crude_engine.drivers.snmp_transport import SNMPHIOS
from crude_engine.engine.interpreter import FeatureEngine

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCAL_GOLD = os.path.join(REPO_ROOT, "local", "atlas", "captures", "gold", "issue-422")
GOLD_TRAP = os.path.join(LOCAL_GOLD, "atlas-v0-422-20270102__get_snmp_trap_destinations__snmp__baseline_read.json")
GOLD_CONFIG = os.path.join(LOCAL_GOLD, "atlas-v0-422-20270102__get_snmp_config__snmp__baseline_read.json")
LOCAL_DIFF = os.path.join(LOCAL_GOLD, "known_bad", "issue-422-buggy-vs-good.json")
KNOWN_BAD = os.path.join(REPO_ROOT, "tests", "fixtures", "known_bad", "issue-422-snmp-security-model.json")

STAGES = ("user_input", "g1_schema", "g2_matrix", "g3_wire_transport", "raw_device_exchange")
MODEL_OID = "1.3.6.1.6.3.12.1.3.1.3"
LEVEL_OID = "1.3.6.1.6.3.12.1.3.1.5"


def _load(path):
    if not os.path.isfile(path):
        pytest.skip(f"local ATLAS capture absent: {os.path.relpath(path, REPO_ROOT)}")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class _StoredSnmp:
    def __init__(self, exchanges):
        self.by_oid = {e["request"].get("oid"): e["response"] for e in exchanges if "oid" in e["request"]}

    def _walk_sync(self, oid):
        resp = self.by_oid.get(oid, {})
        return dict(resp) if isinstance(resp, dict) else resp

    def _get_scalar_sync(self, oid):
        return self.by_oid.get(oid)


def _replay(rec):
    eng = FeatureEngine()
    eng.context = {}
    resolved = eng.resolve_intent(rec["operation"]["method"], is_setter=False, validate=True, trace=True)
    result = eng.execute_resolved(resolved, rec["operation"]["protocol"],
                                  _StoredSnmp(rec["boundaries"]["wire_exchanges"]))
    return result, list(eng.last_trace or [])


def _wire(rec, oid):
    for e in rec["boundaries"]["wire_exchanges"]:
        if e["request"].get("oid") == oid:
            return e["response"]
    return None


def _gate(ev):
    return ev.get("gate", 2 if ev.get("step") == "value_map" else None)


@pytest.mark.parametrize("path", [GOLD_TRAP, GOLD_CONFIG], ids=os.path.basename)
def test_gold_capture_is_gold_and_stage_separable(path):
    rec = _load(path)
    assert rec["verdict"] == "gold"
    assert set(STAGES) | {"egress_value"} <= set(rec["stages"])
    st = rec["stages"]
    assert st["user_input"]["caller_intent"] == rec["boundaries"]["caller_intent"]
    assert st["g3_wire_transport"]["wire_exchanges"] == rec["boundaries"]["wire_exchanges"]
    assert st["raw_device_exchange"]["raw_transport"] == rec["boundaries"]["raw_transport"]
    assert st["egress_value"]["value"] == rec["boundaries"]["egress_value"]
    split = st["g1_schema"]["events"] + st["g2_matrix"]["events"] + st["g3_wire_transport"]["events"]
    assert len(split) == len(rec["boundaries"]["schema_wire_resolve"])
    assert st["unassigned_trace_events"] == []
    for stage, gate in (("g1_schema", 1), ("g2_matrix", 2), ("g3_wire_transport", 3)):
        assert all(_gate(ev) == gate for ev in st[stage]["events"])


def test_gold_trap_destinations_records_device_security_values():
    rec = _load(GOLD_TRAP)
    assert set(_wire(rec, MODEL_OID).values()) == {"1"}
    assert set(_wire(rec, LEVEL_OID).values()) == {"1"}
    raw = rec["stages"]["raw_device_exchange"]["raw_transport"]
    seen = {(vb.get("type"), vb.get("pretty")) for rt in raw
            for vb in ((rt.get("response") or {}).get("varbinds") or [])
            if vb.get("type") in ("SnmpSecurityModel", "SnmpSecurityLevel")}
    assert ("SnmpSecurityModel", "1") in seen
    assert ("SnmpSecurityLevel", "noAuthNoPriv") in seen


def test_gold_trap_destinations_replay_passes_gate3_and_maps_level():
    rec = _load(GOLD_TRAP)
    _, trace = _replay(rec)
    g3 = [e for e in trace if e.get("gate") == 3 and e.get("attr") in
          ("snmptargetparamssecuritymodel", "snmptargetparamssecuritylevel")]
    assert len(g3) == 2 and all(e["result"] == "pass" and e["value"] == "'1'" for e in g3)
    assert any(e.get("check") == "value_map" and e.get("output") == "no-auth" for e in trace)


def test_transport_normalises_security_tc_values_from_gold_raw_exchange():
    from pysnmp.smi import builder
    mb = builder.MibBuilder()
    mb.load_modules("SNMP-FRAMEWORK-MIB")
    model, = mb.import_symbols("SNMP-FRAMEWORK-MIB", "SnmpSecurityModel")
    level, = mb.import_symbols("SNMP-FRAMEWORK-MIB", "SnmpSecurityLevel")
    rec = _load(GOLD_TRAP)
    checked = 0
    for rt in rec["stages"]["raw_device_exchange"]["raw_transport"]:
        for vb in ((rt.get("response") or {}).get("varbinds") or []):
            if vb.get("type") == "SnmpSecurityModel":
                assert SNMPHIOS._normalize(model(int(vb["pretty"]))) == vb["pretty"]
                checked += 1
            elif vb.get("type") == "SnmpSecurityLevel":
                assert vb["pretty"] == "noAuthNoPriv"
                assert SNMPHIOS._normalize(level(1)) == "1"
                checked += 1
    assert checked


def test_local_known_bad_diff_keeps_stages_separate():
    diff = _load(LOCAL_DIFF)
    assert diff["format"] == "crude-known-bad-diff/1"
    fields = {f["field"]: f for f in diff["fields"]}
    assert fields["snmptargetparamssecuritymodel"]["buggy_wire"] == "00"
    assert fields["snmptargetparamssecuritymodel"]["good_wire"] == "1"
    assert fields["snmptargetparamssecuritylevel"]["buggy_wire"] == "00"
    assert fields["snmptargetparamssecuritylevel"]["good_wire"] == "1"
    for side, verdict in (("buggy", "known-bad"), ("good", "gold")):
        assert diff[side]["verdict"] == verdict
        assert set(STAGES) <= set(diff[side]["stages"])
    assert diff["good"]["capture_id"] == _load(GOLD_TRAP)["capture_id"]


def test_public_known_bad_fixture_records_issue_field_diff():
    with open(KNOWN_BAD, encoding="utf-8") as fh:
        fx = json.load(fh)
    assert fx["format"] == "crude-known-bad-diff/1"
    diff = {f["field"]: (f["stored"], f["proven"]) for f in fx["issue_field_diff"]}
    assert diff == {"snmptargetparamssecuritymodel": ("00", "1"),
                    "snmptargetparamssecuritylevel": ("00", "1")}
    assert fx["gold_counterpart"]["verdict"] == "gold"
    blob = json.dumps(fx)
    assert "HiOS" not in blob and "boundaries" not in fx
