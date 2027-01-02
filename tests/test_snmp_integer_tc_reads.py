"""#422: INTEGER textual conventions read as integers over SNMP.

Two causes, both gated here:
  1. SNMP transport normalised by class name, so MIB TC subclasses of Integer
     (SnmpSecurityModel, SnmpSecurityLevel, ...) fell through to hex bytes.
  2. The MIB generator typed those TCs as string, so the matrix decoded them
     through the string row.
"""

import importlib.util
import os

import pytest
import yaml
from hypothesis import given, settings, strategies as st
from pyasn1.type.univ import Integer as Pyasn1Integer

from crude_engine.drivers.snmp_transport import SNMPHIOS
from crude_engine.engine.crude import CRUDE_MATRIX

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIRE_DIR = os.path.join(REPO_ROOT, "crude_engine", "wire")
GENERATOR = os.path.join(REPO_ROOT, "local", "generator", "batch_generate_MIB.py")

INTEGER_TCS = ("SnmpSecurityModel", "SnmpSecurityLevel")
WIRE_ATTRS = {
    ("snmp-target.yaml", "snmptargetparamssecuritymodel"),
    ("snmp-target.yaml", "snmptargetparamssecuritylevel"),
    ("snmp-view-based-acm.yaml", "vacmaccesssecuritymodel"),
    ("snmp-view-based-acm.yaml", "vacmaccesssecuritylevel"),
    ("snmp-view-based-acm.yaml", "vacmsecuritymodel"),
}


def _tc_classes():
    from pysnmp.smi import builder
    mb = builder.MibBuilder()
    mb.load_modules("SNMP-FRAMEWORK-MIB", "SNMPv2-MIB", "SNMPv2-TC")
    out = {}
    for mod, name in (("SNMP-FRAMEWORK-MIB", "SnmpSecurityModel"),
                      ("SNMP-FRAMEWORK-MIB", "SnmpSecurityLevel"),
                      ("SNMP-FRAMEWORK-MIB", "SnmpMessageProcessingModel"),
                      ("SNMPv2-TC", "StorageType"), ("SNMPv2-TC", "RowStatus"),
                      ("SNMPv2-TC", "TestAndIncr")):
        sym, = mb.import_symbols(mod, name)
        out[name] = sym
    return out


try:
    TC = _tc_classes()
except Exception:  # pragma: no cover
    TC = {}

needs_mib = pytest.mark.skipif(not TC, reason="pysnmp MIB modules unavailable")


def _normalize(val):
    return SNMPHIOS._normalize(val)


def _valid_values(cls):
    """Integers the TC accepts: its named values if enumerated, else a BVA sample."""
    named = getattr(cls, "namedValues", None)
    if named:
        return sorted(int(v) for v in named.values())
    return [0, 1, 2, 127, 128, 255, 256, 65535, 2147483646, 2147483647]


@needs_mib
@pytest.mark.parametrize("name", sorted(TC))
def test_integer_tc_subclass_normalises_to_decimal(name):
    cls = TC[name]
    for n in _valid_values(cls):
        val = cls(n)
        assert isinstance(val, Pyasn1Integer)
        assert type(val).__name__ == name
        assert _normalize(val) == str(n)


@needs_mib
@settings(max_examples=60, derandomize=True, deadline=None)
@given(n=st.integers(min_value=0, max_value=2147483647))
def test_hypothesis_snmp_security_model_normalises_to_decimal(n):
    assert _normalize(TC["SnmpSecurityModel"](n)) == str(n)


@needs_mib
def test_security_model_one_is_not_hex_zero():
    assert _normalize(TC["SnmpSecurityModel"](1)) == "1"
    assert _normalize(TC["SnmpSecurityLevel"](1)) == "1"
    assert _normalize(TC["SnmpMessageProcessingModel"](0)) == "0"


def test_plain_types_unchanged():
    from pysnmp.proto.rfc1902 import Integer32, OctetString, ObjectIdentifier
    assert _normalize(Integer32(128)) == "128"
    assert _normalize(OctetString(b"\x00")) == "00"
    assert _normalize(OctetString(b"trap_user")) == "74 72 61 70 5f 75 73 65 72"
    assert _normalize(ObjectIdentifier("1.3.6.1.2.1.1.1")) == "1.3.6.1.2.1.1.1"


def _attrs(path):
    return (yaml.safe_load(open(path)) or {}).get("attributes", {}) or {}


def test_live_wire_types_security_tcs_as_integer():
    seen = set()
    for fname in ("snmp-target.yaml", "snmp-view-based-acm.yaml"):
        for attr, spec in _attrs(os.path.join(WIRE_DIR, fname)).items():
            if isinstance(spec, dict) and spec.get("syntax") in INTEGER_TCS:
                seen.add((fname, attr))
                assert spec.get("type") == "integer", (fname, attr, spec.get("type"))
    assert seen == WIRE_ATTRS


def test_matrix_has_integer_rows_for_security_tcs():
    for tc in INTEGER_TCS:
        assert CRUDE_MATRIX.get((tc, "integer")) == "crude_numeric"


def test_generator_types_security_tcs_by_integer_base():
    spec = importlib.util.spec_from_file_location("batch_generate_MIB", GENERATOR)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    for tc in INTEGER_TCS:
        assert gen.syntax_to_type(tc, tc_info={"syntax": "INTEGER"}) == "integer"
    # Named exceptions that live wire keeps as string stay string.
    assert gen.syntax_to_type("Timeout", tc_info={"syntax": "Integer32"}) == "string"
    assert gen.syntax_to_type("VlanId", tc_info={"syntax": "Integer32"}) == "string"
    assert gen.syntax_to_type("TruthValue", tc_info={"syntax": "INTEGER"}) == "boolean"


# ---
# Known-bad diff fixture for #422 only: tests/fixtures/known_bad/issue-422-snmp-security-model.json.
# Each fixture records one stored capture's bad wire value next to the device
# value and its pysnmp type, the issue, and the verdict. Captures stay unchanged.
# ---

import json

from crude_engine.engine.crude import WireConstraintError
from crude_engine.engine.interpreter import FeatureEngine

KNOWN_BAD_DIR = os.path.join(REPO_ROOT, "tests", "fixtures", "known_bad")
KNOWN_BAD_FILES = [os.path.join(KNOWN_BAD_DIR, "issue-422-snmp-security-model.json")]


def _load_known_bad(path):
    with open(path, encoding="utf-8") as fh:
        fx = json.load(fh)
    assert fx["format"] == "crude-known-bad-diff/1"
    return fx


def _old_normalize(val):
    """Transport normalisation before the #422 fix: integers matched by class name only."""
    type_name = type(val).__name__
    if type_name in ("Integer", "Integer32", "Counter32", "Counter64",
                     "Gauge32", "TimeTicks", "Unsigned32"):
        return str(int(val))
    raw = bytes(val)
    return " ".join(f"{b:02x}" for b in raw)


class _StoredSnmp:
    """Replays stored wire exchanges by OID, like the recorded capture."""

    def __init__(self, exchanges):
        self.by_oid = {e["oid"]: e["response"] for e in exchanges}

    def _walk_sync(self, oid):
        resp = self.by_oid.get(oid, {})
        return dict(resp) if isinstance(resp, dict) else resp

    def _get_scalar_sync(self, oid):
        return self.by_oid.get(oid)


def test_known_bad_fixture_issue_422_present():
    names = [os.path.basename(p) for p in KNOWN_BAD_FILES]
    assert "issue-422-snmp-security-model.json" in names


@needs_mib
@pytest.mark.parametrize("path", KNOWN_BAD_FILES, ids=lambda p: os.path.basename(p))
def test_known_bad_old_transport_reproduces_recorded_value(path):
    fx = _load_known_bad(path)
    dev = fx["device"]
    val = TC[dev["pysnmp_type"]](dev["value"])
    assert type(val).__name__ == dev["pysnmp_type"]
    assert _old_normalize(val) == fx["recorded"]


@needs_mib
@pytest.mark.parametrize("path", KNOWN_BAD_FILES, ids=lambda p: os.path.basename(p))
def test_known_bad_fixed_transport_yields_device_value(path):
    fx = _load_known_bad(path)
    dev = fx["device"]
    val = TC[dev["pysnmp_type"]](dev["value"])
    assert SNMPHIOS._normalize(val) == dev["transport_value"]
    assert SNMPHIOS._normalize(val) != fx["recorded"]


@pytest.mark.parametrize("path", KNOWN_BAD_FILES, ids=lambda p: os.path.basename(p))
def test_known_bad_stored_replay_is_signalled_reject(path):
    fx = _load_known_bad(path)
    verdict = fx["verdict"]
    assert verdict["gate"] == 3 and verdict["kind"] == "signalled_reject"
    assert verdict["error"] == "WireConstraintError"
    eng = FeatureEngine()
    eng.context = {}
    with pytest.raises(WireConstraintError) as exc:
        eng.execute(fx["method"], fx["protocol"], _StoredSnmp(fx["stored_wire_exchanges"]))
    msg = str(exc.value)
    assert fx["field"] in msg
    assert fx["recorded"] in msg
