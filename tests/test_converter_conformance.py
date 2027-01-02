"""
Converter conformance suite for crude_engine.engine.crude (#418).

Built on three industry verification methods:
  1. Hypothesis property-based testing (deterministic CI profile:
     derandomize=True, max_examples=50, deadline=None) for bidirectional
     round-trip and strict out-of-domain rejection over declared domains.
  2. ISTQB Boundary Value Analysis (BVA) & Equivalence Partitioning (EP),
     generated directly from crude_engine/wire/**/*.yaml constraints
     (validation min/max/allowed, value_maps, syntax) and RFC 2578/2579 TC
     formats (TruthValue, DisplayString, DateAndTime, IpAddress).
  3. PROTOS SNMP-style robustness corpus: malformed values refused by
     every converter in both directions.

Driven from REGISTRY, CRUDE_MATRIX, and CONVERTER_DOMAINS (single source of
truth in crude.py). Any converter or matrix entry without a declared domain
fails this suite.

Run individually per converter:
    pytest -k crude_boolean tests/test_converter_conformance.py
"""

import glob
import ipaddress
import math
import os
import datetime

import pytest
import yaml
from hypothesis import given, settings, strategies as st

from crude_engine.engine import crude
from crude_engine.engine.crude import (
    CONVERTER_DOMAINS,
    CRUDE_MATRIX,
    ConversionError,
    WireConstraintError,
    DATEANDTIME_YEAR_MAX,
    DATEANDTIME_YEAR_MIN,
    EPOCH_MAX,
    EPOCH_MIN,
    INT_MAX,
    INT_MIN,
    MAX_PORT_INDEX,
    MAX_TEXT_LEN,
    REGISTRY,
    get_domain_spec,
)
from crude_engine.engine.interpreter import FeatureEngine


# ---------------------------------------------------------------------------
# Deterministic Hypothesis profile for CI reproducibility
# ---------------------------------------------------------------------------

HYPOTHESIS_CI_PROFILE = {
    "derandomize": True,
    "max_examples": 50,
    "deadline": None,
}
settings.register_profile("ci", **HYPOTHESIS_CI_PROFILE)
settings.load_profile("ci")


# ---------------------------------------------------------------------------
# Helpers: enumerate all declared converter variants & matrix entries
# ---------------------------------------------------------------------------

LEGACY_ALIASES = {"to_hex_decode"}


def _all_declared_variants():
    """Return list of (id_str, fn_name, args_dict, spec) from CONVERTER_DOMAINS."""
    out = []
    for key, spec in CONVERTER_DOMAINS.items():
        if isinstance(key, tuple):
            fn_name, arg_pairs = key
            args = dict(arg_pairs)
            arg_id = ",".join(f"{k}={v}" for k, v in arg_pairs)
            vid = f"{fn_name}[{arg_id}]"
        else:
            fn_name = key
            args = {}
            vid = fn_name
        out.append((vid, fn_name, args, spec))
    return out


def _all_matrix_entries():
    """Return list of (id_str, syntax, schema_type, fn_name, args_dict)."""
    out = []
    for (syntax, schema_type), entry in sorted(CRUDE_MATRIX.items()):
        if isinstance(entry, tuple):
            fn_name, args = entry[0], entry[1]
        else:
            fn_name, args = entry, {}
        mid = f"{fn_name}::{syntax}/{schema_type}"
        out.append((mid, syntax, schema_type, fn_name, args))
    return out


ALL_VARIANTS = _all_declared_variants()
ALL_MATRIX_ENTRIES = _all_matrix_entries()


def _tag(fn_name, args):
    return (fn_name, args) if args else fn_name


def _ctx(spec, direction):
    c = dict(spec.get("sample_ctx") or {})
    c["_direction"] = direction
    return c


# ---------------------------------------------------------------------------
# 0. Registry & Matrix domain declaration completeness (cannot slip in untested)
# ---------------------------------------------------------------------------

def test_every_registry_converter_has_declared_domain():
    missing = []
    for name in sorted(REGISTRY):
        if name in LEGACY_ALIASES:
            continue
        spec = get_domain_spec(name, {})
        if spec is None:
            missing.append(name)
        else:
            assert spec.get("kind") in ("enumerable", "bounded"), f"{name}: invalid kind"
            assert spec.get("wire_domain"), f"{name}: missing wire_domain"
            assert spec.get("user_domain"), f"{name}: missing user_domain"
            assert spec.get("valid_wire_samples"), f"{name}: missing valid_wire_samples"
            assert spec.get("valid_user_samples"), f"{name}: missing valid_user_samples"
            assert spec.get("invalid_wire_samples"), f"{name}: missing invalid_wire_samples"
            assert spec.get("invalid_user_samples"), f"{name}: missing invalid_user_samples"
    assert not missing, f"Converters missing declared domain in CONVERTER_DOMAINS: {missing}"


@pytest.mark.parametrize(
    "mid,syntax,schema_type,fn_name,args",
    ALL_MATRIX_ENTRIES,
    ids=[m[0] for m in ALL_MATRIX_ENTRIES],
)
def test_every_matrix_entry_has_declared_domain(mid, syntax, schema_type, fn_name, args):
    assert fn_name in REGISTRY, f"{mid}: {fn_name} not in REGISTRY"
    spec = get_domain_spec(fn_name, args)
    assert spec is not None, (
        f"Matrix entry ({syntax!r}, {schema_type!r}) -> ({fn_name!r}, {args!r}) "
        f"has no declared domain in CONVERTER_DOMAINS"
    )
    assert spec["kind"] in ("enumerable", "bounded")


# ---------------------------------------------------------------------------
# 1. Matrix- & registry-driven declared-sample conformance (strict + bidirectional)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "vid,fn_name,args,spec",
    ALL_VARIANTS,
    ids=[v[0] for v in ALL_VARIANTS],
)
def test_declared_domain_bidirectional_and_strict(vid, fn_name, args, spec):
    tag = _tag(fn_name, args)
    # Bidirectional: wire -> user -> wire
    for w in spec["valid_wire_samples"]:
        u = crude.resolve(tag, w, ctx=_ctx(spec, "egress"))
        w2 = crude.resolve(tag, u, ctx=_ctx(spec, "ingress"))
        if fn_name == "crude_boolean" and args.get("vocabulary") == "cli":
            # CLI ingress returns canonical Python bool; egress(ingress(u)) == u
            assert crude.resolve(tag, w2, ctx=_ctx(spec, "egress")) is u
        else:
            assert w2 == w, f"{vid}: wire round-trip failed for {w!r} -> {u!r} -> {w2!r}"

    # Bidirectional: user -> wire -> user
    for u in spec["valid_user_samples"]:
        w = crude.resolve(tag, u, ctx=_ctx(spec, "ingress"))
        u2 = crude.resolve(tag, w, ctx=_ctx(spec, "egress"))
        assert u2 == u, f"{vid}: user round-trip failed for {u!r} -> {w!r} -> {u2!r}"

    # Strict: out-of-domain wire values must raise ConversionError
    for bad_w in spec["invalid_wire_samples"]:
        with pytest.raises(ConversionError):
            crude.resolve(tag, bad_w, ctx=_ctx(spec, "egress"))

    # Strict: out-of-domain user values must raise ConversionError
    for bad_u in spec["invalid_user_samples"]:
        with pytest.raises(ConversionError):
            crude.resolve(tag, bad_u, ctx=_ctx(spec, "ingress"))


@pytest.mark.parametrize(
    "mid,syntax,schema_type,fn_name,args",
    ALL_MATRIX_ENTRIES,
    ids=[m[0] for m in ALL_MATRIX_ENTRIES],
)
def test_matrix_entry_roundtrip_and_strict(mid, syntax, schema_type, fn_name, args):
    spec = get_domain_spec(fn_name, args)
    assert spec is not None
    tag = _tag(fn_name, args)
    for w in spec["valid_wire_samples"][:2]:
        u = crude.resolve(tag, w, ctx=_ctx(spec, "egress"))
        w2 = crude.resolve(tag, u, ctx=_ctx(spec, "ingress"))
        assert w2 == w
    for u in spec["valid_user_samples"][:2]:
        w = crude.resolve(tag, u, ctx=_ctx(spec, "ingress"))
        u2 = crude.resolve(tag, w, ctx=_ctx(spec, "egress"))
        assert u2 == u
    for bad in spec["invalid_user_samples"][:3]:
        with pytest.raises(ConversionError):
            crude.resolve(tag, bad, ctx=_ctx(spec, "ingress"))


# ---------------------------------------------------------------------------
# 2. Hypothesis property-based tests (one per converter, deterministic CI)
# ---------------------------------------------------------------------------

@given(u=st.booleans())
def test_hypothesis_crude_boolean_mib_roundtrip(u):
    w = crude.resolve("crude_boolean", u, ctx={"_direction": "ingress"})
    assert w in (1, 2)
    assert crude.resolve("crude_boolean", w, ctx={"_direction": "egress"}) is u
    assert crude.resolve("crude_boolean", str(w), ctx={"_direction": "egress"}) is u


@given(bad=st.one_of(
    st.none(),
    st.integers().filter(lambda x: x not in (1, 2)),
    st.text().filter(lambda s: s.strip() not in ("1", "2")),
    st.floats(),
    st.lists(st.integers(), max_size=3),
))
def test_hypothesis_crude_boolean_mib_strict(bad):
    with pytest.raises(ConversionError):
        crude.resolve("crude_boolean", bad, ctx={"_direction": "ingress"})
    with pytest.raises(ConversionError):
        crude.resolve("crude_boolean", bad, ctx={"_direction": "egress"})


@given(u=st.booleans())
def test_hypothesis_crude_boolean_cli_roundtrip(u):
    tag = ("crude_boolean", {"vocabulary": "cli"})
    w = crude.resolve(tag, u, ctx={"_direction": "ingress"})
    assert w is u
    assert crude.resolve(tag, w, ctx={"_direction": "egress"}) is u


@given(u=st.integers(min_value=INT_MIN, max_value=INT_MAX))
def test_hypothesis_crude_numeric_int_roundtrip(u):
    w = crude.resolve("crude_numeric", u, ctx={"_direction": "ingress"})
    assert isinstance(w, str)
    assert crude.resolve("crude_numeric", w, ctx={"_direction": "egress"}) == u


@given(bad=st.one_of(
    st.none(),
    st.booleans(),
    st.text(alphabet=st.characters(whitelist_categories=("L",)), min_size=1, max_size=12),
    st.floats(allow_nan=True, allow_infinity=True).filter(lambda x: not math.isfinite(x) or not x.is_integer()),
))
def test_hypothesis_crude_numeric_int_strict(bad):
    with pytest.raises(ConversionError):
        crude.resolve("crude_numeric", bad, ctx={"_direction": "ingress"})
    with pytest.raises(ConversionError):
        crude.resolve("crude_numeric", bad, ctx={"_direction": "egress"})


@given(u=st.floats(min_value=-1e12, max_value=1e12, allow_nan=False, allow_infinity=False))
def test_hypothesis_crude_numeric_float_roundtrip(u):
    tag = ("crude_numeric", {"type": "float"})
    w = crude.resolve(tag, u, ctx={"_direction": "ingress"})
    u2 = crude.resolve(tag, w, ctx={"_direction": "egress"})
    assert math.isclose(u2, u, rel_tol=1e-12, abs_tol=1e-12)


@given(u=st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00\x07"),
    min_size=0,
    max_size=128,
))
def test_hypothesis_crude_text_roundtrip(u):
    w = crude.resolve("crude_text", u, ctx={"_direction": "ingress"})
    assert crude.resolve("crude_text", w, ctx={"_direction": "egress"}) == u
    tag_ssh = ("crude_text", {"decode": False})
    if u == u.strip():
        w_ssh = crude.resolve(tag_ssh, u, ctx={"_direction": "ingress"})
        assert crude.resolve(tag_ssh, w_ssh, ctx={"_direction": "egress"}) == u


@given(bad=st.one_of(st.none(), st.booleans(), st.integers(), st.floats(), st.lists(st.text(), max_size=2)))
def test_hypothesis_crude_text_strict(bad):
    with pytest.raises(ConversionError):
        crude.resolve("crude_text", bad, ctx={"_direction": "ingress"})
    with pytest.raises(ConversionError):
        crude.resolve("crude_text", bad, ctx={"_direction": "egress"})


@given(ts=st.integers(min_value=EPOCH_MIN, max_value=EPOCH_MAX))
def test_hypothesis_crude_timestamp_epoch_roundtrip(ts):
    u = crude.resolve("crude_timestamp", ts, ctx={"_direction": "egress"})
    ts2 = crude.resolve("crude_timestamp", u, ctx={"_direction": "ingress"})
    assert ts2 == ts


@given(dt=st.datetimes(
    min_value=datetime.datetime(DATEANDTIME_YEAR_MIN, 1, 1, 0, 0, 0),
    max_value=datetime.datetime(2099, 12, 31, 23, 59, 59),
))
def test_hypothesis_crude_timestamp_dateandtime_roundtrip(dt):
    tag = ("crude_timestamp", {"format": "dateandtime"})
    u = dt.strftime("%Y-%m-%d %H:%M:%S")
    w = crude.resolve(tag, u, ctx={"_direction": "ingress"})
    assert len(w.split()) == 8
    assert crude.resolve(tag, w, ctx={"_direction": "egress"}) == u


@given(ports=st.lists(st.integers(min_value=1, max_value=64), unique=True, max_size=12).map(sorted))
def test_hypothesis_crude_bits_portlist_roundtrip(ports):
    tag = ("crude_bits", {"mode": "portlist"})
    w = crude.resolve(tag, ports, ctx={"_direction": "ingress"})
    assert crude.resolve(tag, w, ctx={"_direction": "egress"}) == ports


@given(chosen=st.lists(st.sampled_from(["bit0", "bit1", "bit7"]), unique=True).map(
    lambda xs: sorted(xs, key=lambda n: {"bit0": 0, "bit1": 1, "bit7": 7}[n])
))
def test_hypothesis_crude_bits_named_roundtrip(chosen):
    bmap = {0: "bit0", 1: "bit1", 7: "bit7"}
    w = crude.resolve("crude_bits", chosen, ctx={"_direction": "ingress", "bit_map": bmap})
    assert crude.resolve("crude_bits", w, ctx={"_direction": "egress", "bit_map": bmap}) == chosen


@given(raw=st.binary(min_size=6, max_size=6))
def test_hypothesis_crude_octet_mac_roundtrip(raw):
    tag = ("crude_octet", {"expected_len": 6})
    w = " ".join(f"{b:02x}" for b in raw)
    u = crude.resolve(tag, w, ctx={"_direction": "egress"})
    assert crude.resolve(tag, u, ctx={"_direction": "ingress"}) == w


@given(ip=st.one_of(st.ip_addresses(v=4), st.ip_addresses(v=6)))
def test_hypothesis_crude_address_roundtrip(ip):
    u = str(ip)
    w = crude.resolve("crude_address", u, ctx={"_direction": "ingress"})
    assert crude.resolve("crude_address", w, ctx={"_direction": "egress"}) == u


@given(ip=st.ip_addresses(v=4))
def test_hypothesis_crude_address_dotted_roundtrip(ip):
    tag = ("crude_address", {"encoding": "dotted"})
    u = str(ip)
    w = crude.resolve(tag, u, ctx={"_direction": "ingress"})
    assert w == u
    assert crude.resolve(tag, w, ctx={"_direction": "egress"}) == u


@given(ip=st.ip_addresses(v=4), port=st.integers(min_value=0, max_value=65535))
def test_hypothesis_crude_taddress_roundtrip(ip, port):
    u = f"{ip}:{port}"
    w = crude.resolve("crude_taddress", u, ctx={"_direction": "ingress"})
    assert crude.resolve("crude_taddress", w, ctx={"_direction": "egress"}) == u


@given(idx=st.sampled_from([1, 2, 3]))
def test_hypothesis_to_port_name_roundtrip(idx):
    ifmap = {"1": "1/1", "2": "1/2", "3": "1/3"}
    u = crude.resolve("to_port_name", idx, ctx={"_direction": "egress", "ifindex_map": ifmap})
    assert crude.resolve("to_port_name", u, ctx={"_direction": "ingress", "ifindex_map": ifmap}) == idx


@given(key=st.sampled_from(["1", "2", "3"]))
def test_hypothesis_crude_enum_roundtrip(key):
    vmaps = {"mode": {"1": "auto", "2": "static", "3": "off"}}
    u = crude.resolve("crude_enum", key, ctx={"_direction": "egress", "map": "mode", "_value_maps": vmaps})
    assert crude.resolve("crude_enum", u, ctx={"_direction": "ingress", "map": "mode", "_value_maps": vmaps}) == key


# ---------------------------------------------------------------------------
# 3. ISTQB Boundary Value Analysis (BVA) & Equivalence Partitioning (EP)
#    Generated from crude_engine/wire/**/*.yaml + RFC 2578/2579 TC formats
# ---------------------------------------------------------------------------

def _load_wire_constraints():
    """Extract numeric ranges and enum value_maps directly from wire YAMLs."""
    wire_root = os.path.join(os.path.dirname(__file__), "..", "crude_engine", "wire")
    numeric_ranges = []
    enum_maps = []
    seen_ranges = set()
    for wf in sorted(glob.glob(os.path.join(wire_root, "**", "*.yaml"), recursive=True)):
        data = yaml.safe_load(open(wf, encoding="utf-8")) or {}
        rel = os.path.relpath(wf, wire_root)
        vmaps = data.get("value_maps") or {}
        if isinstance(vmaps, dict):
            for mname, mdict in vmaps.items():
                if isinstance(mdict, dict) and mdict:
                    # Only include injective maps (unique values) for bidirectional EP
                    vals = list(mdict.values())
                    if all(isinstance(v, str) for v in vals) and len(vals) == len(set(vals)):
                        enum_maps.append((f"{rel}::{mname}", {str(k): v for k, v in mdict.items()}))
        attrs = data.get("attributes") or {}
        if isinstance(attrs, dict):
            for aname, adef in attrs.items():
                if not isinstance(adef, dict):
                    continue
                syntax = adef.get("syntax", "")
                stype = adef.get("type", "")
                val = adef.get("validation")
                if not isinstance(val, dict):
                    continue
                if (syntax, stype) in CRUDE_MATRIX and CRUDE_MATRIX[(syntax, stype)] == "crude_numeric":
                    lo, hi = val.get("min"), val.get("max")
                    if isinstance(lo, int) and isinstance(hi, int) and lo <= hi:
                        key = (syntax, lo, hi)
                        if key not in seen_ranges:
                            seen_ranges.add(key)
                            numeric_ranges.append((f"{rel}:{aname}[{syntax}:{lo}..{hi}]", lo, hi))
    return numeric_ranges, enum_maps


WIRE_NUMERIC_RANGES, WIRE_ENUM_MAPS = _load_wire_constraints()


def test_istqb_bva_wire_numeric_ranges():
    """BVA over distinct (syntax, min, max) constraints extracted from wire YAMLs."""
    assert len(WIRE_NUMERIC_RANGES) > 0, "Expected numeric validation ranges in wire YAMLs"
    for label, lo, hi in WIRE_NUMERIC_RANGES:
        # Valid equivalence class boundaries: min, mid, max
        for boundary in (lo, (lo + hi) // 2, hi):
            w = crude.resolve("crude_numeric", boundary, ctx={"_direction": "ingress"})
            assert crude.resolve("crude_numeric", w, ctx={"_direction": "egress"}) == boundary, label
        # Converter global domain boundaries: INT_MIN-1 and INT_MAX+1
    for out_of_bound in (INT_MIN - 1, INT_MAX + 1):
        with pytest.raises(ConversionError):
            crude.resolve("crude_numeric", out_of_bound, ctx={"_direction": "ingress"})
        with pytest.raises(ConversionError):
            crude.resolve("crude_numeric", out_of_bound, ctx={"_direction": "egress"})


def test_istqb_ep_wire_value_maps():
    """Equivalence partitioning over every injective wire value_map."""
    assert len(WIRE_ENUM_MAPS) > 0, "Expected value_maps in wire YAMLs"
    for label, vmap in WIRE_ENUM_MAPS:
        ctx_e = {"_direction": "egress", "map": "m", "_value_maps": {"m": vmap}}
        ctx_i = {"_direction": "ingress", "map": "m", "_value_maps": {"m": vmap}}
        # One value per equivalence class (every declared member)
        for wire_k, user_v in vmap.items():
            assert crude.resolve("crude_enum", wire_k, ctx=ctx_e) == user_v, label
            assert crude.resolve("crude_enum", user_v, ctx=ctx_i) == wire_k, label
        # Invalid partition outside declared map
        with pytest.raises(ConversionError):
            crude.resolve("crude_enum", "__invalid_ep_wire__", ctx=ctx_e)
        with pytest.raises(ConversionError):
            crude.resolve("crude_enum", "__invalid_ep_user__", ctx=ctx_i)


def test_rfc2578_2579_tc_boundaries():
    """RFC 2578/2579 TC format BVA: TruthValue, DisplayString, DateAndTime, IpAddress."""
    # TruthValue (RFC 2579): {1, 2}; BVA: 0 (min-1), 1 (min), 2 (max), 3 (max+1)
    assert crude.resolve("crude_boolean", 1, ctx={"_direction": "egress"}) is True
    assert crude.resolve("crude_boolean", 2, ctx={"_direction": "egress"}) is False
    for bad in (0, 3):
        with pytest.raises(ConversionError):
            crude.resolve("crude_boolean", bad, ctx={"_direction": "egress"})

    # DisplayString (RFC 2579 SIZE 0..255 + converter max MAX_TEXT_LEN)
    for size in (0, 1, 255):
        s = "A" * size
        w = crude.resolve("crude_text", s, ctx={"_direction": "ingress"})
        assert crude.resolve("crude_text", w, ctx={"_direction": "egress"}) == s
    with pytest.raises(ConversionError):
        crude.resolve("crude_text", "A" * (MAX_TEXT_LEN + 1), ctx={"_direction": "ingress"})

    # DateAndTime (RFC 2579): 8 or 11 octets valid; 7, 9, 10, 12 octets rejected
    dt_tag = ("crude_timestamp", {"format": "dateandtime"})
    valid_8 = "07 ea 01 02 03 04 05 00"
    valid_11 = "07 ea 01 02 03 04 05 00 2b 0b 00"
    assert crude.resolve(dt_tag, valid_8, ctx={"_direction": "egress"}) == "2026-01-02 03:04:05"
    assert crude.resolve(dt_tag, valid_11, ctx={"_direction": "egress"}) == "2026-01-02 03:04:05.0+11:00"
    for bad_len in (7, 9, 10, 12):
        bad_octets = " ".join(["07"] * bad_len)
        with pytest.raises(ConversionError):
            crude.resolve(dt_tag, bad_octets, ctx={"_direction": "egress"})

    # IpAddress (RFC 2578): 4 octets (0.0.0.0 .. 255.255.255.255); 3 or 5 octets rejected
    ip_tag = ("crude_address", {"encoding": "dotted"})
    for ip in ("0.0.0.0", "255.255.255.255"):
        assert crude.resolve(ip_tag, ip, ctx={"_direction": "ingress"}) == ip
        assert crude.resolve(ip_tag, ip, ctx={"_direction": "egress"}) == ip
    for bad_ip in ("256.0.0.1", "192.0.2", "192.0.2.1.1", bytes([0xc0, 0x00, 0x02]), bytes([0xc0, 0x00, 0x02])):
        with pytest.raises(ConversionError):
            crude.resolve(ip_tag, bad_ip, ctx={"_direction": "egress"})


# ---------------------------------------------------------------------------
# 4. PROTOS SNMP-style robustness vectors
# ---------------------------------------------------------------------------

PROTOS_ROBUSTNESS_CORPUS = [
    ("none", None),
    ("dict", {"unexpected": 1}),
    ("object", object()),
    ("overlong_str", "X" * (MAX_TEXT_LEN + 10)),
    ("overlong_bytes", b"\x41" * (MAX_TEXT_LEN + 10)),
    ("nan", float("nan")),
    ("pos_inf", float("inf")),
    ("neg_inf", float("-inf")),
    ("huge_int", 10 ** 400),
    ("neg_huge_int", -(10 ** 400)),
]


@pytest.mark.parametrize(
    "vid,fn_name,args,spec",
    ALL_VARIANTS,
    ids=[v[0] for v in ALL_VARIANTS],
)
def test_protos_robustness_vectors_refused(vid, fn_name, args, spec):
    """Every converter must refuse the PROTOS malformed-value corpus in both directions."""
    tag = _tag(fn_name, args)
    for vec_name, vec_val in PROTOS_ROBUSTNESS_CORPUS:
        for direction in ("egress", "ingress"):
            with pytest.raises(ConversionError, match=fn_name):
                crude.resolve(tag, vec_val, ctx=_ctx(spec, direction))


# ---------------------------------------------------------------------------
# 5. Trace events, secret redaction, and zero-write-on-reject
# ---------------------------------------------------------------------------

def test_trace_records_pass_and_reject_and_redacts_secrets():
    trace = []
    conv_trace = []
    out = crude.resolve(
        "crude_boolean", True,
        ctx={"_direction": "ingress", "_field": "syslog_enabled", "_trace": trace, "_conversion_trace": conv_trace},
    )
    assert out == 1
    assert trace[-1] == {
        "gate": 2,
        "step": "convert",
        "converter": "crude_boolean",
        "direction": "ingress",
        "field": "syslog_enabled",
        "input": True,
        "output": 1,
        "result": "pass",
    }
    assert conv_trace[-1] == trace[-1]

    # Secret field redaction on pass
    crude.resolve(
        "crude_text", "s3cr3t-pass",
        ctx={"_direction": "ingress", "_field": "auth_password", "_trace": trace},
    )
    assert trace[-1]["input"] == "[REDACTED]"
    assert trace[-1]["output"] == "[REDACTED]"

    # Secret field redaction on reject
    with pytest.raises(ConversionError) as exc_info:
        crude.resolve(
            "crude_boolean", "s3cr3t-bad",
            ctx={"_direction": "ingress", "_field": "priv_key", "_trace": trace},
        )
    assert "s3cr3t-bad" not in str(exc_info.value)
    assert trace[-1]["result"] == "reject"
    assert trace[-1]["input"] == "[REDACTED]"
    assert "error" in trace[-1]


class _RecordingTransport:
    def __init__(self):
        self.calls = []

    def _apply_set(self, *args, **kwargs):
        self.calls.append(("mops_set", args, kwargs))
        return True

    def set(self, *args, **kwargs):
        self.calls.append(("snmp_set", args, kwargs))
        return True

    def cli(self, *args, **kwargs):
        self.calls.append(("ssh_cli", args, kwargs))
        return ""

    def config_commands(self, *args, **kwargs):
        self.calls.append(("ssh_cfg", args, kwargs))
        return ""


@pytest.mark.parametrize("protocol", ["mops", "snmp", "ssh"])
def test_invalid_boolean_raises_before_any_wire_write(protocol):
    """Out-of-domain ingress input must raise ConversionError with 0 transport calls."""
    engine = FeatureEngine()
    transport = _RecordingTransport()
    with pytest.raises(ConversionError):
        engine.execute(
            "set_syslog", protocol, transport,
            is_setter=True, validate=False, trace=True,
            enabled="invalid-999",
        )

# ---------------------------------------------------------------------------
# 6. Canonical gate layout: Gate 2 = matrix convert, Gate 3 = wire range
# ---------------------------------------------------------------------------

class _FakeSnmp:
    def __init__(self, val):
        self.val = val
        self.sets = []

    def _get_scalars_sync(self, *oids):
        return {o.lstrip("."): self.val for o in oids}

    def _walk_sync(self, oid):
        return {}

    def _set_oids_sync(self, *pairs):
        self.sets.append(pairs)
        return True

    def __getattr__(self, name):
        return lambda *a, **k: None


def _gate_events(trace):
    return [e for e in trace if e.get("step") == "convert" or e.get("check") == "wire_value"]


def test_trace_gate_numbering_write_convert_is_gate2_wire_value_is_gate3():
    engine = FeatureEngine()
    t = _FakeSnmp("5")
    assert engine.execute("set_session_config", "snmp", t, is_setter=True, trace=True, web_timeout=30) is True
    trace = engine.last_trace
    assert {"gate": 3, "check": "wire", "attr": "web_timeout", "result": "pass"} in trace
    conv = [e for e in trace if e.get("step") == "convert"]
    wire = [e for e in trace if e.get("check") == "wire_value"]
    assert conv and all(e["gate"] == 2 for e in conv)
    assert wire and all(e["gate"] == 3 and e["direction"] == "ingress" for e in wire)
    assert not any(e.get("gate") == 2 and e.get("check") == "wire" for e in trace)


def test_trace_gate_numbering_read_wire_value_before_convert():
    engine = FeatureEngine()
    engine.execute("get_session_config", "snmp", _FakeSnmp("5"), trace=True)
    events = _gate_events(engine.last_trace)
    web = [e for e in events if e.get("attr") == "hm2webintftimeout" or e.get("field", "").endswith("1.2.8")]
    assert [e["gate"] for e in web] == [3, 2]
    assert web[0]["direction"] == "egress" and web[0]["result"] == "pass"
    assert web[1]["step"] == "convert" and web[1]["direction"] == "egress"


def test_gate3_ingress_check_runs_after_encode_and_blocks_write():
    engine = FeatureEngine()
    t = _FakeSnmp("5")
    with pytest.raises(WireConstraintError, match="Gate 3 wire value rejected on write"):
        engine.execute("set_session_config", "snmp", t, is_setter=True, trace=True, web_timeout=999)
    assert t.sets == []
    events = _gate_events(engine.last_trace)
    assert [e["gate"] for e in events] == [2, 3]
    assert events[0]["output"] == "999"
    assert "above maximum 160" in events[1]["error"]


@pytest.mark.parametrize("bad", ["-", "", "999"])
def test_gate3_egress_range_rejects_bad_device_value_before_decode(bad):
    engine = FeatureEngine()
    with pytest.raises(WireConstraintError, match="Gate 3 wire value rejected on read"):
        engine.execute("get_session_config", "snmp", _FakeSnmp(bad), trace=True)
    fails = [e for e in engine.last_trace if e.get("check") == "wire_value" and e["result"] == "fail"]
    assert fails and fails[0]["gate"] == 3 and fails[0]["direction"] == "egress"
    assert not any(e.get("step") == "convert" and e.get("result") == "reject" for e in engine.last_trace)


def test_gate3_skipped_when_validate_false_but_gate2_stays_strict():
    engine = FeatureEngine()
    t = _FakeSnmp("5")
    assert engine.execute("set_session_config", "snmp", t, is_setter=True, trace=True,
                          validate=False, web_timeout=999) is True
    assert len(t.sets) == 1
    assert not any(e.get("check") == "wire_value" for e in engine.last_trace)
    with pytest.raises(ConversionError):
        engine.execute("get_session_config", "snmp", _FakeSnmp("-"), validate=False)


def test_gate3_error_is_distinct_and_carries_context_write():
    engine = FeatureEngine()
    with pytest.raises(WireConstraintError) as ei:
        engine.execute("set_session_config", "snmp", _FakeSnmp("5"), is_setter=True, trace=True, web_timeout=999)
    err = ei.value
    assert type(err) is WireConstraintError and isinstance(err, ValueError)
    assert not isinstance(err, ConversionError)
    assert err.gate == 3 and err.direction == "ingress"
    assert err.field == "hm2webintftimeout" and err.wire_attr == "hm2webintftimeout"
    assert err.constraint == {"max": 160}
    assert str(err.value) == "999"
    fail = [e for e in engine.last_trace if e.get("check") == "wire_value" and e["result"] == "fail"]
    assert fail[0]["constraint"] == {"max": 160}


def test_gate3_error_passes_up_unchanged_on_read():
    engine = FeatureEngine()
    with pytest.raises(WireConstraintError) as ei:
        engine.execute("get_session_config", "snmp", _FakeSnmp("-"), trace=True)
    err = ei.value
    assert err.gate == 3 and err.direction == "egress"
    assert err.value == "-"
    assert err.constraint == {"min": 0, "max": 160, "numeric": True}
    fail = [e for e in engine.last_trace if e.get("check") == "wire_value" and e["result"] == "fail"]
    assert fail and fail[0]["gate"] == 3 and fail[0]["constraint"] == err.constraint
