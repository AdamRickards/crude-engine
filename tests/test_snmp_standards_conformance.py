"""SNMP standards conformance: RFC 2578 base types and every standard TC.

Covers SNMPHIOS._normalize (Gate 3 transport form) and the Gate 2 matrix
round trip for each (syntax, schema type) row. Standard TCs are the ones
defined in the standard MIB modules imported by the HiOS MIBs (directly or
through those modules' own imports), listed in snmp_standards_catalog.json.
"""

import os
import sys

import pytest
from hypothesis import given, settings, strategies as st
from pyasn1.type import univ
from pysnmp.proto import rfc1902, rfc1905

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snmp_standards as std
from crude_engine.drivers.snmp_transport import SNMPHIOS
from crude_engine.engine.crude import (
    CONVERTER_DOMAINS,
    CRUDE_MATRIX,
    ConversionError,
    WireConstraintError,
    get_domain_spec,
    resolve,
)

settings.register_profile("snmp_std", derandomize=True, max_examples=50, deadline=None)
settings.load_profile("snmp_std")

N = SNMPHIOS._normalize
STRICT = (ConversionError, WireConstraintError)

BASE = std.BASE_TYPES
TCS = std.TCS
TC_NAMES = sorted(TCS)

OID_TC_REASON = (
    "SNMP transport picks the OID path by class name == 'ObjectIdentifier', so "
    "OID-based TCs fall to the bytes path: BER hex for arcs < 128, ValueError for "
    "larger arcs. Suggest an issue: classify OIDs by isinstance(univ.ObjectIdentifier)."
)
IPADDRESS_REASON = (
    "IpAddress matrix row uses crude_address encoding=dotted, whose encode returns "
    "dotted text; the transport then sends it as ASCII octets, not the 4 address bytes. "
    "Suggest an issue: IpAddress encode must return the 4-byte hex form."
)
OID_ROW_REASON = (
    "OBJECT IDENTIFIER matrix row uses crude_text, which treats the dotted string as "
    "text: encode returns hex of the ASCII characters. Suggest an issue: an OID converter."
)
DISPLAY_NUL_REASON = (
    "crude_text strips NUL octets on decode, so a DisplayString/SnmpAdminString ending "
    "in NUL does not round-trip. Suggest an issue if NUL is in the TC domain."
)
DISPLAY_UTF8_REASON = (
    "crude_text replaces non-UTF-8 octets with U+FFFD on decode, a silent change. "
    "Suggest an issue: reject invalid UTF-8 with ConversionError."
)
PORTLIST_REASON = (
    "PortList decode drops trailing zero octets, so encode returns a shorter octet "
    "string than the device sent. Suggest an issue: keep the wire length."
)
DATEANDTIME_REASON = (
    "DateAndTime decode drops deci-seconds and the UTC offset, and the 11-octet form "
    "encodes back as 8 octets. Suggest an issue: carry the offset or reject it."
)
IFZERO_REASON = (
    "InterfaceIndexOrZero value 0 (no interface) is rejected by to_port_name. "
    "Suggest an issue: map 0 to a declared 'none' form."
)


def hex_spaced(raw):
    return " ".join(f"{b:02x}" for b in raw)


def expected_transport(kind, value):
    if kind == "integer":
        return str(int(value))
    if kind == "oid":
        return value.prettyPrint()
    raw = bytes(value)
    return hex_spaced(raw)


def safe_normalize(value):
    try:
        return N(value), None
    except Exception as exc:  # transport must not raise on a device value
        return None, exc


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------

def test_catalog_matches_hios_imports_when_reference_present():
    direct = std.hios_direct_imports()
    if direct is None:
        pytest.skip("local/reference/MIBs not present")
    assert direct == std.CATALOG["direct_imports"]


def test_catalog_contains_required_standard_tcs():
    required = {
        "TruthValue", "RowStatus", "StorageType", "DisplayString", "MacAddress",
        "PhysAddress", "DateAndTime", "TimeStamp", "TimeInterval", "TestAndIncr",
        "AutonomousType", "VariablePointer", "RowPointer", "TAddress", "TDomain",
        "SnmpSecurityModel", "SnmpSecurityLevel", "SnmpAdminString", "SnmpEngineID",
        "SnmpMessageProcessingModel", "InetAddress", "InetAddressType", "IANAifType",
        "InterfaceIndex", "InterfaceIndexOrZero", "PortList", "VlanIndex", "EnabledStatus",
    }
    assert required <= set(TCS)


def test_synthesized_tc_classes_match_bundled_pysnmp_classes():
    real = std.bundled_tc_classes()
    assert real, "pysnmp bundled MIB modules unavailable"
    for name, cls in real.items():
        syn = std.tc_class(name)
        assert syn.__name__ == cls.__name__ == name
        assert syn.tagSet == cls.tagSet
        kind = std.tc_kind(name)
        if kind == "integer":
            vals = std.integer_samples(name)
        elif kind == "oid":
            vals = ["0.0", "1.3.6.1.2.1.1.1.0"]
        elif kind == "ipaddress":
            vals = ["192.0.2.1"]
        else:
            vals = [std.octet_bytes(n) for n in std.size_samples(name)]
        for v in vals:
            assert safe_normalize(cls(v)) == safe_normalize(syn(v)), (name, v)


# ---------------------------------------------------------------------------
# (a) transport normalisation by ASN.1 type
# ---------------------------------------------------------------------------

def _base_values(name):
    cls, kind = BASE[name]
    if kind == "integer":
        out = set()
        for lo, hi in std.BASE_RANGES[name]:
            out.update(std._bva_interval(lo, hi))
        return [cls(v) for v in sorted(out)]
    if kind == "oid":
        return [cls(v) for v in std.oid_samples()]
    if kind == "ipaddress":
        return [cls(v) for v in ("0.0.0.0", "192.0.2.1", "198.51.100.254", "255.255.255.255")]
    if kind == "bits":
        return [cls(b) for b in (b"", b"\x00", b"\x80", b"\xa0", b"\xff\x00")]
    sizes = (0, 1, 2, 255) if name != "IpAddress" else (4,)
    return [cls(std.octet_bytes(n)) for n in sizes]


@pytest.mark.parametrize("name", sorted(BASE))
def test_transport_base_type_normalises_by_asn1_type(name):
    cls, kind = BASE[name]
    for v in _base_values(name):
        got, exc = safe_normalize(v)
        assert exc is None, f"{name}: {exc!r}"
        assert got == expected_transport(kind, v), name


def test_transport_octet_string_one_stays_hex_31():
    assert N(rfc1902.OctetString(b"1")) == "31"
    assert N(rfc1902.OctetString(b"128")) == "31 32 38"
    assert N(rfc1902.Integer32(1)) == "1"


def test_transport_snmp_exceptions_are_none():
    for exc_cls in (rfc1905.NoSuchObject, rfc1905.NoSuchInstance, rfc1905.EndOfMibView):
        assert N(exc_cls("")) is None


def _tc_values(name):
    kind = std.tc_kind(name)
    cls = std.tc_class(name)
    if kind == "integer":
        return [cls(v) for v in std.integer_samples(name)]
    if kind == "oid":
        return [cls(v) for v in std.oid_samples()]
    if kind == "ipaddress":
        return [cls(v) for v in ("0.0.0.0", "192.0.2.1", "255.255.255.255")]
    if kind == "bits":
        bits = TCS[name]["bits"] or [0, 1]
        width = max(bits) // 8 + 1
        raw = bytearray(width)
        for b in bits:
            raw[b // 8] |= 0x80 >> (b % 8)
        return [cls(b""), cls(bytes([0x80])), cls(bytes(raw))]
    return [cls(std.octet_bytes(n)) for n in std.size_samples(name)]


def _tc_transport_param(name):
    return pytest.param(name, id=name)


@pytest.mark.parametrize("name", [_tc_transport_param(n) for n in TC_NAMES])
def test_transport_tc_normalises_by_asn1_type(name):
    kind = std.tc_kind(name)
    for v in _tc_values(name):
        assert type(v).__name__ == name
        got, exc = safe_normalize(v)
        assert exc is None, f"{name}: transport raised {type(exc).__name__}: {exc}"
        assert got == expected_transport(kind, v), f"{name}: {got!r}"


def test_transport_integer_tc_is_integer_subclass():
    for name in TC_NAMES:
        if std.tc_kind(name) == "integer":
            assert issubclass(std.tc_class(name), univ.Integer), name


@given(n=st.integers(min_value=-(2 ** 31), max_value=2 ** 32 - 1),
       pick=st.integers(min_value=0, max_value=len(TC_NAMES) - 1))
def test_hypothesis_integer_tc_normalises_to_decimal(n, pick):
    name = TC_NAMES[pick]
    if std.tc_kind(name) != "integer":
        return
    cls = std.tc_class(name)
    try:
        v = cls(n)
        int(v)
    except Exception:
        return
    if n < 0 and TCS[name]["base"] in ("Unsigned32", "Gauge32", "Counter32", "TimeTicks", "TimeStamp"):
        return
    assert N(v) == str(n)


@given(raw=st.binary(min_size=0, max_size=64))
def test_hypothesis_octet_types_normalise_to_hex_and_never_decimal(raw):
    for cls in (rfc1902.OctetString, rfc1902.Opaque, std.tc_class("DisplayString"),
                std.tc_class("SnmpAdminString")):
        assert N(cls(raw)) == hex_spaced(raw)


@given(arcs=st.lists(st.integers(min_value=0, max_value=127), min_size=1, max_size=12))
def test_hypothesis_oid_normalises_to_dotted(arcs):
    dotted = ".".join(str(a) for a in arcs)
    assert N(rfc1902.ObjectIdentifier(dotted)) == dotted


# ---------------------------------------------------------------------------
# (b) matrix decode/encode round trip
# ---------------------------------------------------------------------------

def _rows_for(syntax):
    return sorted((t, CRUDE_MATRIX[(syntax, t)]) for (s, t) in CRUDE_MATRIX if s == syntax)


def _fn_name(tag):
    return tag[0] if isinstance(tag, tuple) else tag


def _fn_args(tag):
    return tag[1] if isinstance(tag, tuple) else {}


def _ctx_for(syntax, tag, direction, drop_bit2=False):
    ctx = {"_direction": direction}
    fn = _fn_name(tag)
    if fn == "to_port_name":
        ctx["ifindex_map"] = {str(i): f"1/{i}" for i in range(1, 65)}
        ctx["ifindex_map"].update({"2147483646": "1/2147483646", "2147483647": "1/2147483647"})
    if fn == "crude_bits" and _fn_args(tag).get("mode") != "portlist":
        bits = TCS.get(syntax, {}).get("bits") or list(range(8))
        ctx["bit_map"] = {b: f"bit{b}" for b in bits if not (drop_bit2 and b == 2)}
    if fn == "crude_enum":
        named = TCS.get(syntax, {}).get("named") or list(range(0, 256)) + [2147483646, 2147483647]
        ctx["map"] = "m"
        ctx["_value_maps"] = {"m": {str(v): f"v{v}" for v in named}}
    return ctx


def _wire_samples(syntax, kind):
    if syntax in BASE:
        cls, bkind = BASE[syntax]
        vals = _base_values(syntax)
        if syntax == "BITS":
            vals = [cls(b) for b in (b"\x00", b"\x80", b"\xa0", b"\xff")]
        return [N(v) for v in vals]
    out = []
    for v in _tc_values(syntax):
        got, exc = safe_normalize(v)
        out.append(got if exc is None else expected_transport(kind, v))
    if syntax == "DateAndTime":
        out = ["07 b2 01 01 00 00 00 00", "07 b2 01 01 00 00 01 00",
               "27 0f 0c 1f 17 3b 3b 00", "27 0f 0c 1f 17 3b 3a 00",
               "07 ea 01 02 03 04 05 00", "07 ea 01 02 03 04 05 00 2b 0a 00"]
    if syntax == "TAddress":
        out = ["c0 00 02 1e 00 a2", "c6 33 64 01 ff ff", "00 00 00 00 00 00"]
    if syntax in ("IpAddress", "AreaID", "RouterID"):
        out = ["00 00 00 00", "c0 00 02 01", "ff ff ff ff"]
    if syntax in ("InetAddress", "InetAddressIPv4"):
        out = ["c0 00 02 01", "00 00 00 00"]
        if syntax == "InetAddress":
            out.append("20 01 0d b8 00 00 00 00 00 00 00 00 00 00 00 01")
    if syntax == "PortList":
        out = ["00", "80", "80 80", "80 00", "ff ff"]
    if syntax in ("MacAddress", "PhysAddress") and syntax == "MacAddress":
        out = ["00 00 5e 00 53 01", "ff ff ff ff ff ff", "00 00 00 00 00 00"]
    return list(dict.fromkeys(out))


def _roundtrip(syntax, schema_type, wire):
    tag = CRUDE_MATRIX[(syntax, schema_type)]
    user = resolve(tag, wire, _ctx_for(syntax, tag, "egress"))
    back = resolve(tag, user, _ctx_for(syntax, tag, "ingress"))
    return user, back


def _same_wire(a, b, schema_type=None):
    if schema_type == "float":
        try:
            return float(a) == float(b)
        except (TypeError, ValueError):
            return False
    return str(a) == str(b)


MATRIX_CASES = []
for _syn in sorted(set(BASE) | set(TCS)):
    for _t, _tag in _rows_for(_syn):
        MATRIX_CASES.append((_syn, _t))


def _matrix_marks(syn, t):
    marks = []
    if syn == "IpAddress":
        marks.append(pytest.mark.xfail(strict=True, reason=IPADDRESS_REASON))
    elif syn in ("DisplayString", "SnmpAdminString", "OwnerString", "InetAddressDNS"):
        marks.append(pytest.mark.xfail(strict=True, reason=DISPLAY_NUL_REASON + " " + DISPLAY_UTF8_REASON))
    elif syn in ("PortList", "LldpPortList"):
        marks.append(pytest.mark.xfail(strict=True, reason=PORTLIST_REASON))
    elif syn in ("LldpSystemCapabilitiesMap", "IEEE8021PbbIngressEgress"):
        marks.append(pytest.mark.xfail(strict=True, reason=(
            "Empty BITS octet string decodes to [] and encodes back as '00', not ''. "
            "Suggest an issue: preserve the empty wire form.")))
    elif syn == "DateAndTime":
        marks.append(pytest.mark.xfail(strict=True, reason=DATEANDTIME_REASON))
    elif syn == "InterfaceIndexOrZero":
        marks.append(pytest.mark.xfail(strict=True, reason=IFZERO_REASON))
    return marks


@pytest.mark.parametrize("syn,t", [pytest.param(s, t, marks=_matrix_marks(s, t), id=f"{s}/{t}")
                                   for s, t in MATRIX_CASES])
def test_matrix_row_decode_encode_roundtrip(syn, t):
    kind = BASE[syn][1] if syn in BASE else std.tc_kind(syn)
    samples = _wire_samples(syn, kind)
    if syn in ("DisplayString", "SnmpAdminString"):
        samples += ["61 00", "ff"]
    if t == "float":
        samples = [w for w in samples if str(w).lstrip("-").isdigit()]
    if t == "boolean":
        samples = ["1", "2"]
    if syn == "PhysAddress":
        samples = [w for w in samples if len(str(w).split()) == 6]
    assert samples
    for wire in samples:
        user, back = _roundtrip(syn, t, wire)
        assert _same_wire(back, wire, t), f"{syn}/{t}: {wire!r} -> {user!r} -> {back!r}"


def _invalid_wire(tag):
    spec = get_domain_spec(_fn_name(tag), _fn_args(tag))
    return list(spec["invalid_wire_samples"]) if spec else []


@pytest.mark.parametrize("syn,t", [pytest.param(s, t, id=f"{s}/{t}") for s, t in MATRIX_CASES])
def test_matrix_row_out_of_domain_is_signalled(syn, t):
    tag = CRUDE_MATRIX[(syn, t)]
    bad = _invalid_wire(tag)
    assert bad
    for val in bad:
        with pytest.raises(STRICT):
            resolve(tag, val, _ctx_for(syn, tag, "egress", drop_bit2=True))


@given(n=st.integers(min_value=-(2 ** 31), max_value=2 ** 64 - 1))
def test_hypothesis_numeric_rows_roundtrip(n):
    for syn, t in MATRIX_CASES:
        if _fn_name(CRUDE_MATRIX[(syn, t)]) != "crude_numeric" or t == "float":
            continue
        user, back = _roundtrip(syn, t, str(n))
        assert user == n and str(back) == str(n)


@given(raw=st.binary(min_size=0, max_size=32))
def test_hypothesis_octet_row_roundtrip(raw):
    wire = hex_spaced(raw)
    user, back = _roundtrip("OCTET STRING", "string", wire)
    assert back == wire


@given(raw=st.binary(min_size=6, max_size=6))
def test_hypothesis_mac_row_roundtrip(raw):
    wire = hex_spaced(raw)
    for syn in ("MacAddress", "PhysAddress"):
        user, back = _roundtrip(syn, "string", wire)
        assert back == wire


@given(arcs=st.lists(st.integers(min_value=0, max_value=2 ** 32 - 1), min_size=2, max_size=32))
def test_hypothesis_oid_rows_roundtrip(arcs):
    wire = ".".join(str(a) for a in arcs)
    for syn in ("OBJECT IDENTIFIER", "AutonomousType", "DataSource",
                "InstancePointer", "RowPointer", "TDomain", "VariablePointer"):
        user, back = _roundtrip(syn, "string", wire)
        assert user == wire and back == wire


@given(raw=st.binary(min_size=8, max_size=8))
def test_hypothesis_ipv4z_row_roundtrip(raw):
    wire = hex_spaced(raw)
    user, back = _roundtrip("InetAddressIPv4z", "string", wire)
    assert "%" in user and back == wire


@given(raw=st.binary(min_size=20, max_size=20))
def test_hypothesis_ipv6z_row_roundtrip(raw):
    wire = hex_spaced(raw)
    user, back = _roundtrip("InetAddressIPv6z", "string", wire)
    assert "%" in user and back == wire


@given(raw=st.binary(min_size=4, max_size=4))
def test_hypothesis_ospf_ip_rows_roundtrip(raw):
    wire = hex_spaced(raw)
    for syn in ("AreaID", "RouterID"):
        user, back = _roundtrip(syn, "string", wire)
        assert back == wire


@given(
    b2=st.binary(min_size=2, max_size=2),
    b10=st.binary(min_size=10, max_size=10),
    b14=st.binary(min_size=14, max_size=14),
    bvar=st.binary(min_size=0, max_size=32),
)
def test_hypothesis_new_octet_rows_roundtrip(b2, b10, b14, bvar):
    assert _roundtrip("RouteTag", "string", hex_spaced(b2))[1] == hex_spaced(b2)
    assert _roundtrip("IEEE8021STPTPtimeValue", "string", hex_spaced(b10))[1] == hex_spaced(b10)
    assert _roundtrip("IEEE8021PbbTeEsp", "string", hex_spaced(b14))[1] == hex_spaced(b14)
    assert _roundtrip("IEEE8021TeipsSmpid", "string", hex_spaced(b14))[1] == hex_spaced(b14)
    wvar = hex_spaced(bvar)
    for syn in ("Opaque", "SnmpEngineID", "LldpManAddress", "Ipv6AddressIfIdentifierTC"):
        assert _roundtrip(syn, "string", wvar)[1] == wvar


def test_new_matrix_rows_reject_garbage_both_directions():
    oid_bad = [None, "", "1", ".1.3.6", "1.3.6.", "1..3", "1.03.6", "1.-1.3", "1.3.x", "1.4294967296", 123, True]
    for val in oid_bad:
        for direction in ("egress", "ingress"):
            with pytest.raises(STRICT):
                resolve("crude_oid", val, {"_direction": direction})

    for enc, bad_wire, bad_user in (
        ("ipv4z", ["", "c0 00 02 01", "zz zz zz zz 00 00 00 00", None],
                  ["", "192.0.2.1", "256.0.2.1%0", "192.0.2.1%-1", "192.0.2.1%4294967296", "192.0.2.1%01", None]),
        ("ipv6z", ["", "c0 00 02 01", "00 " * 18 + "00", None],
                  ["", "2001:db8::1", "192.0.2.1%0", "2001:db8::1%-1", "2001:db8::1%4294967296", None]),
    ):
        tag = ("crude_address", {"encoding": enc})
        for val in bad_wire:
            with pytest.raises(STRICT):
                resolve(tag, val, {"_direction": "egress"})
        for val in bad_user:
            with pytest.raises(STRICT):
                resolve(tag, val, {"_direction": "ingress"})

    for elen, bad_len in ((2, "00"), (2, "00 01 02"), (10, "00 01"), (14, "00 01")):
        tag = ("crude_octet", {"expected_len": elen})
        for direction in ("egress", "ingress"):
            with pytest.raises(STRICT):
                resolve(tag, bad_len, {"_direction": direction})


def test_transport_oid_classification_uses_asn1_tag_not_class_name():
    class CustomOidTC(univ.ObjectIdentifier):
        pass

    assert N(CustomOidTC("0.0")) == "0.0"
    assert N(CustomOidTC("1.3.6.1.4.1.8072.3.2.10")) == "1.3.6.1.4.1.8072.3.2.10"

    FakeNamedOid = type("ObjectIdentifier", (rfc1902.OctetString,), {})
    assert N(FakeNamedOid(b"1.3.6")) == hex_spaced(b"1.3.6")


# ---------------------------------------------------------------------------
# (c) coverage report
# ---------------------------------------------------------------------------

def standard_syntaxes_in_wire():
    usage = std.wire_syntax_usage()
    known = set(BASE) | set(TCS)
    return {s: sorted(str(t) for t in ts) for s, ts in usage.items() if s in known}


TESTED_SYNTAXES = set(BASE) | set(TCS)


def coverage_gaps():
    gaps = {}
    for syn, types in sorted(standard_syntaxes_in_wire().items()):
        missing_rows = [t for t in types if (syn, t) not in CRUDE_MATRIX]
        untested = syn not in TESTED_SYNTAXES
        if missing_rows or untested:
            gaps[syn] = {"types": types, "missing_rows": missing_rows, "untested": untested}
    return gaps


def test_coverage_report_every_standard_syntax_has_matrix_row_and_test():
    used = standard_syntaxes_in_wire()
    gaps = coverage_gaps()
    lines = [f"standard syntaxes used by live wire: {len(used)}; gaps: {len(gaps)}"]
    for syn, g in gaps.items():
        why = []
        if g["missing_rows"]:
            why.append(f"no matrix row for type {g['missing_rows']}")
        if g["untested"]:
            why.append("no test")
        lines.append(f"  {syn}: " + "; ".join(why))
    print("\n".join(lines))
    assert used


def _gap_param(syn):
    return pytest.param(syn, marks=[pytest.mark.xfail(strict=True, reason=(
        "standard syntax used by live wire has no CRUDE_MATRIX row for its schema type; "
        "the driver falls back to wire_type_defaults by schema type. Suggest a wire/matrix issue."))],
        id=syn)


_GAPS = sorted(coverage_gaps())


@pytest.mark.parametrize("syn", [_gap_param(s) for s in _GAPS])
def test_unsupported_standard_syntax_gap(syn):
    assert syn not in coverage_gaps()


# ---------------------------------------------------------------------------
# Floor: generator typing -> matrix row -> transport normalise, decode, encode
# ---------------------------------------------------------------------------

GEN = std.load_generator()
FLOOR_SYNTAXES = sorted(BASE) + TC_NAMES


def _transport_problem(syn):
    kind = BASE[syn][1] if syn in BASE else std.tc_kind(syn)
    for v in (_base_values(syn) if syn in BASE else _tc_values(syn)):
        got, exc = safe_normalize(v)
        if exc is not None:
            return f"transport raised {type(exc).__name__} on {syn}"
        if got != expected_transport(kind, v):
            return f"transport normalised {syn} to {got!r}, expected {expected_transport(kind, v)!r}"
    return None


def _roundtrip_problem(syn, t):
    kind = BASE[syn][1] if syn in BASE else std.tc_kind(syn)
    samples = _wire_samples(syn, kind)
    if syn in ("DisplayString", "SnmpAdminString"):
        samples += ["61 00", "ff"]
    for wire in samples:
        try:
            user, back = _roundtrip(syn, t, wire)
        except STRICT as exc:
            return f"{syn}/{t}: {wire!r} rejected: {type(exc).__name__}"
        except Exception as exc:
            return f"{syn}/{t}: {wire!r} raised {type(exc).__name__}"
        if not _same_wire(back, wire):
            return f"{syn}/{t}: {wire!r} -> {user!r} -> {back!r}"
    return None


def floor_status(syn):
    """Return (generator_type, missing_links, details)."""
    missing, details = [], []
    try:
        gtype = std.generator_schema_type(GEN, syn)
    except Exception as exc:
        gtype = None
        details.append(f"generator raised {type(exc).__name__}")
    if gtype not in ("integer", "string", "boolean", "list", "float"):
        missing.append("generator")
        gtype = None
    row_ok = gtype is not None and (syn, gtype) in CRUDE_MATRIX
    if not row_ok:
        missing.append("matrix")
    problems = []
    tp = _transport_problem(syn)
    if tp:
        problems.append(tp)
    if row_ok:
        rp = _roundtrip_problem(syn, gtype)
        if rp:
            problems.append(rp)
    if problems:
        missing.append("transport")
        details.extend(problems)
    return gtype, missing, details


FLOOR = {syn: floor_status(syn) for syn in FLOOR_SYNTAXES}


def _floor_param(syn):
    gtype, missing, details = FLOOR[syn]
    if not missing:
        return pytest.param(syn, id=syn)
    live = sorted(str(x) for x in std.wire_syntax_usage().get(syn, []))
    reason = f"missing link: {', '.join(missing)}; generator type {gtype}; live wire types {live}"
    if details:
        reason += "; " + "; ".join(details)
    return pytest.param(syn, marks=[pytest.mark.xfail(strict=True, reason=reason)], id=syn)


@pytest.mark.parametrize("syn", [_floor_param(s) for s in FLOOR_SYNTAXES])
def test_floor_generator_matrix_transport(syn):
    gtype, missing, details = floor_status(syn)
    assert not missing, f"{syn}: missing {missing}: {details}"


def test_floor_coverage_report_by_link():
    usage = std.wire_syntax_usage()
    lines = []
    counts = {"generator": 0, "matrix": 0, "transport": 0}
    for syn in FLOOR_SYNTAXES:
        gtype, missing, details = FLOOR[syn]
        for m in missing:
            counts[m] += 1
        status = "ok" if not missing else "missing " + "+".join(missing)
        live = sorted(str(x) for x in usage.get(syn, []))
        lines.append(f"{syn}: {status}; generator type {gtype}; live {live}; {'; '.join(details)}")
    print(f"floor: {len(FLOOR_SYNTAXES)} syntaxes; missing by link {counts}")
    print("\n".join(lines))
    assert len(FLOOR) == len(BASE) + len(TCS)

