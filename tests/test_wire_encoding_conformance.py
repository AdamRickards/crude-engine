"""Offline type-driven wire encoding conformance tests (RFC 2578).

Walks crude_engine/wire/*.yaml and crude_engine/schemas/*.yaml using fake
transports. Known #411 defects are marked xfail(strict=True) so fix PRs flip
them to pass.
"""
from __future__ import annotations

import glob
import ipaddress
import os
import sys

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from crude_engine import FeatureEngine
from crude_engine.drivers.mops_driver import MOPSDriver
from crude_engine.drivers.snmp_driver import SNMPDriver
from crude_engine.engine import crude

WIRE_DIR = os.path.join(ROOT, "crude_engine", "wire")
SCHEMA_DIR = os.path.join(ROOT, "crude_engine", "schemas")
MATRIX_PATH = os.path.join(ROOT, "crude_engine", "engine", "crude_matrix.yaml")


class FakeMOPSTransport:
    def __init__(self, existing_rows=None, fail_on=None):
        self.calls = []
        self.existing_rows = existing_rows if existing_rows is not None else {}
        self.fail_on = fail_on or {}

    def _apply_set(self, mib, node, values, index=None):
        rec = {
            "mib": mib,
            "node": node,
            "values": {k: str(v) for k, v in dict(values).items()},
            "index": dict(index) if isinstance(index, dict) else index,
        }
        self.calls.append(rec)
        if node in self.fail_on:
            raise self.fail_on[node]
        return True

    def get_multi(self, queries):
        return dict(self.existing_rows)


class FakeSNMPTransport:
    def __init__(self, walk_rows=None, fail_oid_prefix=None):
        self.sets = []
        self.walk_rows = walk_rows if walk_rows is not None else {}
        self.fail_oid_prefix = fail_oid_prefix

    def _set_oids_sync(self, *pairs):
        batch = [(str(o), str(v)) for o, v in pairs]
        self.sets.append(batch)
        if self.fail_oid_prefix:
            for oid, _ in batch:
                if oid.startswith(self.fail_oid_prefix):
                    raise RuntimeError(f"simulated SNMP SET error on {oid}")
        return True

    def _walk_sync(self, oid):
        return dict(self.walk_rows.get(str(oid), {}))


def rfc2578_subids(kind: str, value) -> str:
    """Reference RFC 2578 §7.7 OID suffix encoder."""
    if kind == "integer":
        return str(int(value))
    if kind == "ip_address":
        return ".".join(str(b) for b in ipaddress.IPv4Address(str(value)).packed)
    if kind == "var_octet_string":
        raw = value if isinstance(value, (bytes, bytearray)) else str(value).encode("utf-8")
        return ".".join([str(len(raw))] + [str(b) for b in raw])
    if kind == "inet_ipv4":
        raw = ipaddress.IPv4Address(str(value)).packed
        return ".".join([str(len(raw))] + [str(b) for b in raw])
    if kind == "implied_string":
        raw = value if isinstance(value, (bytes, bytearray)) else str(value).encode("utf-8")
        return ".".join(str(b) for b in raw)
    if kind == "fixed_octet_string":
        if isinstance(value, (bytes, bytearray)):
            raw = bytes(value)
        else:
            raw = bytes(int(p, 16) for p in str(value).replace(":", " ").split())
        return ".".join(str(b) for b in raw)
    raise ValueError(f"unknown kind: {kind}")


def load_all_wire_files():
    out = {}
    for path in sorted(glob.glob(os.path.join(WIRE_DIR, "*.yaml"))):
        with open(path, encoding="utf-8") as fh:
            out[os.path.basename(path)] = yaml.safe_load(fh) or {}
    return out


def load_all_schemas():
    out = {}
    for path in sorted(glob.glob(os.path.join(SCHEMA_DIR, "*.yaml"))):
        with open(path, encoding="utf-8") as fh:
            out[os.path.basename(path)] = yaml.safe_load(fh) or {}
    return out


# ---------------------------------------------------------------------------
# 1. RFC 2578 index shapes (baseline passing cases)
# ---------------------------------------------------------------------------

def test_rfc2578_reference_encoder_shapes():
    assert rfc2578_subids("integer", 42) == "42"
    assert rfc2578_subids("ip_address", "192.0.2.10") == "192.0.2.10"
    assert rfc2578_subids("var_octet_string", "abc") == "3.97.98.99"
    assert rfc2578_subids("implied_string", "crudetest1") == "99.114.117.100.101.116.101.115.116.49"
    assert rfc2578_subids("fixed_octet_string", "aa:bb:cc:dd:ee:ff") == "170.187.204.221.238.255"
    assert (
        ".".join([rfc2578_subids("integer", 1), rfc2578_subids("inet_ipv4", "192.0.2.22")])
        == "1.4.192.0.2.22"
    )


@pytest.mark.parametrize("method,kwargs,expected_mops_idx,expected_snmp_suffix", [
    (
        "create_syslog_server",
        {"server_index": 3, "ip": "192.0.2.10"},
        {"hm2LogSyslogServerIndex": "3"},
        rfc2578_subids("integer", 3),
    ),
    (
        "create_dns_server",
        {"server_index": 2, "address": "192.0.2.12"},
        {"hm2DnsClientServerIndex": "2"},
        rfc2578_subids("integer", 2),
    ),
    (
        "create_vlan",
        {"vlan_id": 3999},
        {"dot1qVlanIndex": "3999"},
        rfc2578_subids("integer", 3999),
    ),
])
def test_scalar_integer_index_mops_and_snmp(method, kwargs, expected_mops_idx, expected_snmp_suffix):
    engine = FeatureEngine()
    mt = FakeMOPSTransport()
    engine.execute(method, "mops", mt, is_setter=True, **kwargs)
    assert mt.calls, f"no MOPS SETs recorded for {method}"
    assert mt.calls[0]["index"] == expected_mops_idx

    st = FakeSNMPTransport()
    engine.execute(method, "snmp", st, is_setter=True, **kwargs)
    assert st.sets, f"no SNMP SETs recorded for {method}"
    first_oid = st.sets[0][0][0]
    assert first_oid.endswith("." + expected_snmp_suffix), f"got OID {first_oid}"


def test_driver_index_encoder_ip_and_fixed_mac_and_composite():
    st = FakeSNMPTransport()
    drv = SNMPDriver(
        st,
        attr_types={
            "ipIdx": "string",
            "macIdx": "string",
            "intIdx": "integer",
        },
        attr_syntaxes={
            "ipIdx": "IpAddress",
            "macIdx": "MacAddress",
            "intIdx": "Integer32",
        },
    )
    assert drv._resolve_oid_suffix("192.0.2.10", index_field="ipIdx") == rfc2578_subids("ip_address", "192.0.2.10")
    assert drv._resolve_oid_suffix("aa:bb:cc:dd:ee:ff", index_field="macIdx") == rfc2578_subids("fixed_octet_string", "aa:bb:cc:dd:ee:ff")
    assert drv._resolve_oid_suffix({"intIdx": 7, "ipIdx": "192.0.2.10"}) == "7.192.0.2.10"


def test_mops_tacacs_create_composite_index():
    engine = FeatureEngine()
    mt = FakeMOPSTransport()
    engine.execute("create_tacacs_server", "mops", mt, is_setter=True, tacacs_address="192.0.2.22")
    assert len(mt.calls) == 1
    assert mt.calls[0]["index"] == {
        "hm2AgentTacacsServerIpAddrType": "1",
        "hm2AgentTacacsServerIpAddress": "c0 00 02 16",
    }
    assert mt.calls[0]["values"] == {"hm2AgentTacacsServerStatus": "4"}


def test_mops_implied_string_user_index():
    engine = FeatureEngine()
    mt = FakeMOPSTransport()
    engine.execute("create_user", "mops", mt, is_setter=True, username="crudetest1", password="Xx1!password")
    assert mt.calls
    assert mt.calls[0]["index"] == {"hm2UserName": "63 72 75 64 65 74 65 73 74 31"}


# ---------------------------------------------------------------------------
# 2. Wire-driven value encoding & round-trip per protocol
# ---------------------------------------------------------------------------

def test_matrix_value_roundtrips_across_protocols():
    with open(MATRIX_PATH, encoding="utf-8") as fh:
        raw_matrix = yaml.safe_load(fh) or {}

    samples = {
        "crude_boolean": [(True, 1), (False, 2)],
        "crude_numeric": [(0, "0"), (1, "1"), (3999, "3999")],
        "crude_text": [("crudetest1", "63 72 75 64 65 74 65 73 74 31")],
        "crude_octet": [("aa:bb:cc:dd:ee:ff", "aa bb cc dd ee ff")],
        "crude_address": [("192.0.2.22", "c0 00 02 16")],
        "crude_taddress": [("192.0.2.30", "c0 00 02 1e 00 a2")],
    }

    for syntax, type_map in raw_matrix.items():
        if syntax == "polarity_vocabularies" or not isinstance(type_map, dict):
            continue
        for schema_type, entry in type_map.items():
            fn_name = entry["function"] if isinstance(entry, dict) else entry
            args = entry.get("args", {}) if isinstance(entry, dict) else {}
            tag = (fn_name, args) if args else fn_name

            if fn_name == "crude_boolean":
                for py_val, wire_val in samples["crude_boolean"]:
                    enc = crude.resolve(tag, py_val, ctx={"_direction": "ingress"})
                    assert enc == wire_val, f"{syntax}/{schema_type} ingress"
                    dec = crude.resolve(tag, str(enc), ctx={"_direction": "egress"})
                    assert dec is py_val, f"{syntax}/{schema_type} egress"
            elif fn_name == "crude_numeric":
                for py_val, wire_val in samples["crude_numeric"]:
                    enc = crude.resolve(tag, py_val, ctx={"_direction": "ingress"})
                    assert str(enc) == wire_val, f"{syntax}/{schema_type} ingress"
                    dec = crude.resolve(tag, enc, ctx={"_direction": "egress"})
                    assert dec == py_val, f"{syntax}/{schema_type} egress"
            elif fn_name == "crude_text":
                py_val, hex_val = samples["crude_text"][0]
                enc = crude.resolve(tag, py_val, ctx={"_direction": "ingress"})
                assert enc == hex_val, f"{syntax}/{schema_type} MOPS/SNMP ingress"
                dec = crude.resolve(tag, enc, ctx={"_direction": "egress"})
                assert dec == py_val, f"{syntax}/{schema_type} MOPS/SNMP egress"
                ssh_enc = crude.resolve(("crude_text", {"decode": False}), py_val, ctx={"_direction": "ingress"})
                assert ssh_enc == py_val
                assert crude.resolve(("crude_text", {"decode": False}), ssh_enc, ctx={"_direction": "egress"}) == py_val
            elif fn_name == "crude_octet":
                elen = args.get("expected_len")
                if elen:
                    octs = [f"{(0xaa + i) & 0xff:02x}" for i in range(elen)]
                    py_val, hex_val = ":".join(octs), " ".join(octs)
                else:
                    py_val, hex_val = samples["crude_octet"][0]
                enc = crude.resolve(tag, py_val, ctx={"_direction": "ingress"})
                assert enc == hex_val
                dec = crude.resolve(tag, enc, ctx={"_direction": "egress"})
                assert dec.lower() == py_val
            elif fn_name == "crude_address":
                enc_mode = args.get("encoding")
                if enc_mode == "ipv4z":
                    py_val, hex_val = "192.0.2.22%1", "c0 00 02 16 00 00 00 01"
                elif enc_mode == "ipv6z":
                    py_val = "2001:db8::1%2"
                    hex_val = "20 01 0d b8 00 00 00 00 00 00 00 00 00 00 00 01 00 00 00 02"
                else:
                    py_val, hex_val = samples["crude_address"][0]
                enc = crude.resolve(tag, py_val, ctx={"_direction": "ingress"})
                if enc_mode == "dotted":
                    assert enc == py_val
                else:
                    assert enc == hex_val
                dec = crude.resolve(tag, enc, ctx={"_direction": "egress"})
                assert dec == py_val
            elif fn_name == "crude_oid":
                oid_val = "1.3.6.1.2.1.1.1.0"
                enc = crude.resolve(tag, oid_val, ctx={"_direction": "ingress"})
                assert enc == oid_val
                dec = crude.resolve(tag, enc, ctx={"_direction": "egress"})
                assert dec == oid_val
            elif fn_name == "crude_taddress":
                py_val, hex_val = samples["crude_taddress"][0]
                enc = crude.resolve(tag, py_val, ctx={"_direction": "ingress", "port": 162})
                assert enc == hex_val
                dec = crude.resolve(tag, enc, ctx={"_direction": "egress"})
                assert dec == f"{py_val}:162"
            elif fn_name == "crude_bits" and args.get("mode") == "portlist":
                enc = crude.resolve(tag, [1, 3, 8], ctx={"_direction": "ingress"})
                assert enc == "a1"
                assert crude.resolve(tag, enc, ctx={"_direction": "egress"}) == [1, 3, 8]


# ---------------------------------------------------------------------------
# 3. Exhaust enums, value_maps, and RowStatus
# ---------------------------------------------------------------------------

def test_exhaust_schema_value_maps_and_row_status():
    schemas = load_all_schemas()
    for fn, sdef in schemas.items():
        for aname, adef in (sdef.get("attributes") or {}).items():
            if isinstance(adef, dict) and isinstance(adef.get("value_map"), dict):
                raise AssertionError(f"{fn}:{aname} still declares a schema-level dict value_map")

    wires = load_all_wire_files()
    checked = 0
    for fn, wdef in wires.items():
        vmaps = wdef.get("value_maps") or {}
        for aname, adef in (wdef.get("attributes") or {}).items():
            if not isinstance(adef, dict):
                continue
            for proto, psrc in (adef.get("sources") or {}).items():
                if not isinstance(psrc, dict):
                    continue
                for branch in (psrc, psrc.get("read"), psrc.get("write")):
                    if not isinstance(branch, dict) or "value_map" not in branch:
                        continue
                    spec = branch["value_map"]
                    vmap = vmaps.get(spec) if isinstance(spec, str) else spec
                    assert isinstance(vmap, dict) and vmap, f"{fn}:{aname}:{proto} unresolved value_map {spec!r}"
                    assert crude.is_value_map_bijective(vmap), f"{fn}:{aname}:{proto} non-bijective value_map {spec!r}"
                    for wire_k, human_v in vmap.items():
                        assert crude.apply_value_map(wire_k, vmap, direction="egress") == human_v
                        assert crude.apply_value_map(human_v, vmap, direction="ingress") == wire_k
                        checked += 1
    assert checked > 50

    for rs in (1, 2, 3, 4, 5, 6):
        enc = crude.resolve("crude_numeric", rs, ctx={"_direction": "ingress"})
        assert enc == str(rs)
        assert crude.resolve("crude_numeric", enc, ctx={"_direction": "egress"}) == rs


# ---------------------------------------------------------------------------
# 4. Range boundary negatives across all wire files
# ---------------------------------------------------------------------------

def test_wire_range_boundaries_accept_edges_and_reject_out_of_range():
    wires = load_all_wire_files()
    checked = 0
    for fn, wdef in wires.items():
        for aname, adef in (wdef.get("attributes") or {}).items():
            if not isinstance(adef, dict):
                continue
            val = adef.get("validation")
            if not isinstance(val, dict):
                continue
            if "min" in val:
                mn = val["min"]
                if isinstance(mn, (int, float)):
                    assert FeatureEngine._validate_wire_value(mn, adef, aname) is None, f"{fn}:{aname} min={mn}"
                    assert FeatureEngine._validate_wire_value(mn - 1, adef, aname) is not None, f"{fn}:{aname} min-1"
                    checked += 1
            if "max" in val:
                mx = val["max"]
                if isinstance(mx, (int, float)):
                    assert FeatureEngine._validate_wire_value(mx, adef, aname) is None, f"{fn}:{aname} max={mx}"
                    assert FeatureEngine._validate_wire_value(mx + 1, adef, aname) is not None, f"{fn}:{aname} max+1"
                    checked += 1
    assert checked > 100


# ---------------------------------------------------------------------------
# 5. Required #411 defect cases — xfail(strict=True)
# ---------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="SNMP IMPLIED string index sends literal name instead of ASCII subids (#411)")
def test_xfail_snmp_implied_string_user():
    engine = FeatureEngine()
    expected = rfc2578_subids("implied_string", "crudetest1")

    st_create = FakeSNMPTransport()
    engine.execute("create_user", "snmp", st_create, is_setter=True, username="crudetest1", password="Xx1!password")
    assert st_create.sets[0][0][0].endswith("." + expected), f"got {st_create.sets[0][0][0]}"

    st_del = FakeSNMPTransport(walk_rows={"1.3.6.1.4.1.248.11.24.1.1.1.1.9": {expected: "1"}})
    engine.execute("delete_user", "snmp", st_del, is_setter=True, index="crudetest1")
    assert st_del.sets[0][0][0].endswith("." + expected), f"got {st_del.sets[0][0][0]}"


@pytest.mark.xfail(strict=True, reason="SNMP IMPLIED string index sends literal trap name instead of ASCII subids (#411)")
def test_xfail_snmp_implied_string_trap():
    engine = FeatureEngine()
    expected = rfc2578_subids("implied_string", "crudetrap")

    st_create = FakeSNMPTransport()
    engine.execute("create_snmp_trap_dest", "snmp", st_create, is_setter=True, name="crudetrap", address="192.0.2.30")
    assert st_create.sets[0][0][0].endswith("." + expected), f"got {st_create.sets[0][0][0]}"

    st_del = FakeSNMPTransport(walk_rows={
        "1.3.6.1.6.3.12.1.2.1.9": {expected: "1"},
        "1.3.6.1.6.3.12.1.3.1.7": {expected: "1"},
    })
    engine.execute("delete_snmp_trap_dest", "snmp", st_del, is_setter=True, name="crudetrap")
    assert st_del.sets[0][0][0].endswith("." + expected), f"got {st_del.sets[0][0][0]}"


@pytest.mark.xfail(strict=True, reason="SNMP TACACS composite index omits InetAddressType and length prefix (#411)")
def test_xfail_tacacs_snmp_composite_index():
    engine = FeatureEngine()
    expected = f"{rfc2578_subids('integer', 1)}.{rfc2578_subids('inet_ipv4', '192.0.2.22')}"
    st = FakeSNMPTransport()
    engine.execute("create_tacacs_server", "snmp", st, is_setter=True, tacacs_address="192.0.2.22")
    assert st.sets[0][0][0].endswith("." + expected), f"got {st.sets[0][0][0]}"


@pytest.mark.xfail(strict=True, reason="MOPS delete_tacacs_server drops hm2AgentTacacsServerIpAddrType (#411)")
def test_xfail_tacacs_mops_delete_includes_addr_type():
    engine = FeatureEngine()
    mt = FakeMOPSTransport(existing_rows={
        "HM2-PLATFORM-TACACSCLIENT-MIB": {
            "hm2AgentTacacsServerEntry": [
                {
                    "hm2AgentTacacsServerIpAddrType": "1",
                    "hm2AgentTacacsServerIpAddress": "c0 00 02 16",
                    "hm2AgentTacacsServerStatus": "1",
                }
            ]
        }
    })
    engine.execute("delete_tacacs_server", "mops", mt, is_setter=True, index="192.0.2.22")
    assert mt.calls[0]["index"] == {
        "hm2AgentTacacsServerIpAddrType": "1",
        "hm2AgentTacacsServerIpAddress": "c0 00 02 16",
    }


def test_vlanid_mops_numeric_index():
    engine = FeatureEngine()
    mt = FakeMOPSTransport()
    engine.execute("create_router_vri", "mops", mt, is_setter=True, vri_vlan_id=3999)
    assert mt.calls[0]["index"] == {"hm2AgentSwitchIpVlanId": "3999"}


def test_vrid_mops_and_snmp_numeric_index():
    engine = FeatureEngine(context={"ifindex_map": {"48": "vlan/3999"}})
    mt = FakeMOPSTransport()
    engine.execute(
        "create_vrrp", "mops", mt, is_setter=True, validate=False,
        index={"ifIndex": 48, "vrrpOperVrId": 1},
        interface="vlan/3999", vrid=1, primary_ip="172.31.213.1",
    )
    assert mt.calls[0]["index"] == {"ifIndex": "48", "vrrpOperVrId": "1"}

    st = FakeSNMPTransport()
    engine.execute(
        "create_vrrp", "snmp", st, is_setter=True, validate=False,
        index={"ifIndex": 48, "vrrpOperVrId": 1},
        interface="vlan/3999", vrid=1, primary_ip="172.31.213.1",
    )
    assert st.sets[0][0][0].endswith(".48.1"), f"got {st.sets[0][0][0]}"


def test_vrrp_schema_default_validate():
    engine = FeatureEngine(context={"ifindex_map": {"48": "vlan/3999"}})
    mt = FakeMOPSTransport()
    engine.execute(
        "create_vrrp", "mops", mt, is_setter=True,
        interface="vlan/3999", vrid=1, primary_ip="172.31.213.1",
    )
    assert mt.calls

    mt2 = FakeMOPSTransport()
    engine.execute(
        "create_vrrp_tracking", "mops", mt2, is_setter=True,
        track_interface="vlan/3999", track_vrid=1, track_name="crudetrk", decrement=10,
    )
    assert mt2.calls


@pytest.mark.xfail(strict=True, reason="Trap linked_tables filter compares schema names to protocol keys and drops all fields (#411)")
def test_xfail_trap_linked_tables_send_fields():
    engine = FeatureEngine()
    mt = FakeMOPSTransport()
    engine.execute("create_snmp_trap_dest", "mops", mt, is_setter=True, name="crudetrap", address="192.0.2.30")
    written_cols = {k for call in mt.calls for k in call["values"]}
    assert "snmpTargetAddrTAddress" in written_cols
    assert "snmpTargetParamsSecurityName" in written_cols


@pytest.mark.xfail(strict=True, reason="SNMP create_row appends raw index dict to field OID at snmp_driver.py:820 (#411)")
def test_xfail_snmp_vrrp_field_oid_uses_encoded_suffix():
    engine = FeatureEngine(context={"ifindex_map": {"48": "vlan/3999"}})
    st = FakeSNMPTransport()
    engine.execute(
        "create_vrrp", "snmp", st, is_setter=True, validate=False,
        index={"ifIndex": 48, "vrrpOperVrId": 1},
        interface="vlan/3999", vrid=1, primary_ip="172.31.213.1",
    )
    all_oids = [oid for batch in st.sets for oid, _ in batch]
    assert len(all_oids) >= 2
    for oid in all_oids:
        assert "{" not in oid and "}" not in oid, f"dict repr leaked into OID: {oid}"


@pytest.mark.xfail(strict=True, reason="SNMP create_row swallows failed createAndWait field SETs and returns True (#411)")
def test_xfail_snmp_create_row_raises_on_field_set_failure():
    engine = FeatureEngine()
    st = FakeSNMPTransport(fail_oid_prefix="1.3.6.1.4.1.248.11.23.1.5.10.1.2")
    with pytest.raises(RuntimeError):
        engine.execute("create_syslog_server", "snmp", st, is_setter=True, server_index=1, ip="192.0.2.10")


@pytest.mark.xfail(strict=True, reason="delete_row returns True even when target row does not exist (#411)")
def test_xfail_delete_missing_returns_false():
    engine = FeatureEngine()
    st = FakeSNMPTransport(walk_rows={"1.3.6.1.4.1.248.11.23.1.5.10.1.7": {}})
    res_snmp = engine.execute("delete_syslog_server", "snmp", st, is_setter=True, server_index=8)
    assert res_snmp is False

    mt = FakeMOPSTransport(existing_rows={})
    res_mops = engine.execute("delete_syslog_server", "mops", mt, is_setter=True, server_index=8)
    assert res_mops is False
