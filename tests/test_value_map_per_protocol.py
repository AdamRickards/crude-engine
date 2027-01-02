"""Per-protocol bijective value_map conformance & regression proof (#419)."""

import glob
import os
import pytest
import yaml
from hypothesis import given, settings, strategies as st

from crude_engine.engine import crude
from crude_engine.engine.crude import ConversionError
from crude_engine.engine.interpreter import FeatureEngine

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMAS_DIR = os.path.join(REPO_ROOT, "crude_engine", "schemas")
WIRE_DIR = os.path.join(REPO_ROOT, "crude_engine", "wire")


class FakeMOPSTransport:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = responses or {}

    def _apply_set(self, mib, table, values, index=None):
        self.calls.append({"mib": mib, "table": table, "values": dict(values), "index": index})
        return True

    def get_attribute(self, mib, table, attrs, index=None):
        return {a: self.responses.get(a, "1") for a in attrs}


class FakeSNMPTransport:
    def __init__(self, responses=None):
        self.sets = []
        self.responses = responses or {}

    def _set_oids_sync(self, *oid_values):
        self.sets.append(list(oid_values))
        return True

    def get(self, oids):
        return {o: self.responses.get(o, "1") for o in oids}

    def walk(self, oid):
        return {}


def _iter_wire_files():
    for pattern in ("*.yaml", "ssh/*.yaml"):
        for path in sorted(glob.glob(os.path.join(WIRE_DIR, pattern))):
            with open(path, encoding="utf-8") as fh:
                yield os.path.relpath(path, WIRE_DIR), yaml.safe_load(fh) or {}


def _iter_protocol_value_maps():
    for rel, wdef in _iter_wire_files():
        vmaps = wdef.get("value_maps") or {}
        for aname, adef in (wdef.get("attributes") or {}).items():
            if not isinstance(adef, dict):
                continue
            for proto, psrc in (adef.get("sources") or {}).items():
                if not isinstance(psrc, dict):
                    continue
                seen_specs = set()
                for branch in (psrc, psrc.get("read"), psrc.get("write")):
                    if not isinstance(branch, dict) or "value_map" not in branch:
                        continue
                    spec = branch["value_map"]
                    key = spec if isinstance(spec, str) else id(spec)
                    if key in seen_specs:
                        continue
                    seen_specs.add(key)
                    vmap = vmaps.get(spec) if isinstance(spec, str) else spec
                    yield rel, aname, proto, spec, vmap


# ---------------------------------------------------------------------------
# 1. Schema neutrality & wire per-protocol bijectivity
# ---------------------------------------------------------------------------

def test_schemas_have_no_dict_value_maps():
    """Schemas must remain protocol-neutral: only string context maps allowed."""
    offenders = []
    for path in sorted(glob.glob(os.path.join(SCHEMAS_DIR, "*.yaml"))):
        with open(path, encoding="utf-8") as fh:
            doc = yaml.safe_load(fh) or {}
        for aname, adef in (doc.get("attributes") or {}).items():
            if isinstance(adef, dict) and isinstance(adef.get("value_map"), dict):
                offenders.append(f"{os.path.basename(path)}::{aname}")
    assert offenders == [], f"Schema dict value_maps found: {offenders}"


def test_all_protocol_value_maps_are_bijective_and_roundtrip():
    """Every sources.<proto>.value_map resolves, is bijective, and round-trips strictly."""
    count = 0
    for rel, aname, proto, spec, vmap in _iter_protocol_value_maps():
        assert isinstance(vmap, dict) and vmap, f"{rel}:{aname}:{proto} missing map {spec!r}"
        assert crude.is_value_map_bijective(vmap), (
            f"{rel}:{aname}:{proto} map {spec!r} not bijective: "
            f"{crude.value_map_duplicates(vmap)}"
        )
        for wire_k, user_v in vmap.items():
            got_user = crude.apply_value_map(wire_k, vmap, direction="egress", map_name=str(spec))
            assert type(got_user) is type(user_v) and got_user == user_v
            got_wire = crude.apply_value_map(got_user, vmap, direction="ingress", map_name=str(spec))
            assert got_wire == wire_k
            count += 1
    assert count > 150


@pytest.mark.parametrize("bad_input", [
    None, "", "UNKNOWN_SENTINEL_999", -99999, 99999, 3.14, [], {}, b"\x00", "\x00bad",
])
def test_protocol_value_maps_strictly_reject_unknown_inputs(bad_input):
    """ISTQB/PROTOS: unknown wire keys and unknown user values raise ConversionError."""
    vmap = {"1": "active", "2": "passive"}
    with pytest.raises(ConversionError):
        crude.apply_value_map(bad_input, vmap, direction="egress", map_name="sample")
    with pytest.raises(ConversionError):
        crude.apply_value_map(bad_input, vmap, direction="ingress", map_name="sample")


def test_bool_int_distinction_in_value_map():
    """Python True == 1 / False == 0 must not collide in bijective maps."""
    bool_map = {"1": True, "2": False}
    assert crude.apply_value_map(True, bool_map, direction="ingress") == "1"
    assert crude.apply_value_map(False, bool_map, direction="ingress") == "2"
    with pytest.raises(ConversionError):
        crude.apply_value_map(1, bool_map, direction="ingress")
    with pytest.raises(ConversionError):
        crude.apply_value_map(0, bool_map, direction="ingress")


def test_non_bijective_read_alias_maps_cannot_be_reversed():
    """Any non-bijective wire map raises ConversionError if reversed on ingress."""
    non_bij = 0
    for rel, wdef in _iter_wire_files():
        for mname, mdef in (wdef.get("value_maps") or {}).items():
            if not isinstance(mdef, dict):
                continue
            if not crude.is_value_map_bijective(mdef):
                non_bij += 1
                sample_v = next(v for k, v in mdef.items() if k != "default")
                with pytest.raises(ConversionError):
                    crude.apply_value_map(sample_v, mdef, direction="ingress", map_name=mname)
    assert non_bij > 0


# ---------------------------------------------------------------------------
# 2. Hypothesis property-based bijective round-trip & strictness
# ---------------------------------------------------------------------------

_token = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=12).filter(lambda s: s != "default")


@settings(max_examples=50)
@given(pairs=st.lists(st.tuples(_token, _token), min_size=1, max_size=8, unique_by=lambda p: p[0]))
def test_hypothesis_bijective_value_map_roundtrip(pairs):
    vals = [v for _, v in pairs]
    vmap = dict(pairs)
    if len(set(vals)) == len(vals):
        assert crude.is_value_map_bijective(vmap)
        for k, v in vmap.items():
            assert crude.apply_value_map(k, vmap, direction="egress") == v
            assert crude.apply_value_map(v, vmap, direction="ingress") == k
        with pytest.raises(ConversionError):
            crude.apply_value_map("__never_in_map__", vmap, direction="egress")
        with pytest.raises(ConversionError):
            crude.apply_value_map("__never_in_map__", vmap, direction="ingress")
    else:
        assert not crude.is_value_map_bijective(vmap)
        with pytest.raises(ConversionError):
            crude.apply_value_map(vals[0], vmap, direction="ingress")


# ---------------------------------------------------------------------------
# 3. End-to-end ARP (#336/#419) and migrated field regressions
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("field,wire_field", [
    ("validate_src_mac", "hm2AgentDaiSrcMacValidate"),
    ("validate_dst_mac", "hm2AgentDaiDstMacValidate"),
    ("validate_ip", "hm2AgentDaiIPValidate"),
])
def test_arp_global_writes_send_1_and_2_on_mops_and_snmp(field, wire_field):
    engine = FeatureEngine()
    for val, expected in ((True, "1"), (False, "2")):
        mt = FakeMOPSTransport()
        engine.execute("set_arp_inspection", "mops", mt, is_setter=True, **{field: val})
        assert mt.calls[-1]["values"][wire_field] == expected

        st_t = FakeSNMPTransport()
        engine.execute("set_arp_inspection", "snmp", st_t, is_setter=True, **{field: val})
        assert str(st_t.sets[-1][0][1]) == expected


def test_interface_autoneg_and_loop_protection_writes():
    engine = FeatureEngine()

    mt = FakeMOPSTransport()
    engine.execute("set_interface", "mops", mt, is_setter=True, index="1", autoneg_enabled=False)
    assert mt.calls[-1]["values"]["ifMauAutoNegAdminStatus"] == "2"

    mt2 = FakeMOPSTransport()
    engine.execute(
        "set_loop_protection", "mops", mt2, is_setter=True, index="1",
        lp_port_enabled=False, lp_port_mode="passive", lp_port_action="auto-disable",
    )
    vals = mt2.calls[-1]["values"]
    assert vals["hm2AgentKeepalivePortState"] == "2"
    assert vals["hm2AgentKeepalivePortMode"] == "2"
    assert vals["hm2AgentKeepalivePortRxAction"] == "11"


def test_vlan_ingress_acceptable_frame_types_and_trace():
    engine = FeatureEngine()
    mt = FakeMOPSTransport()
    engine.execute(
        "set_vlan_ingress", "mops", mt, is_setter=True, index="1",
        acceptable_frame_types="admitOnlyVlanTagged", trace=True,
    )
    assert mt.calls[-1]["values"]["dot1qPortAcceptableFrameTypes"] == "2"
    vm_events = [e for e in (engine.last_trace or []) if e.get("check") == "value_map"]
    assert vm_events and vm_events[0]["gate"] == 2
    assert vm_events[0]["direction"] == "ingress"
    assert vm_events[0]["input"] == "admitOnlyVlanTagged"
    assert vm_events[0]["output"] == "2"
    assert vm_events[0]["result"] == "pass"

    with pytest.raises(ConversionError):
        engine.execute(
            "set_vlan_ingress", "mops", mt, is_setter=True, index="1",
            acceptable_frame_types="bogusFrameType",
        )
