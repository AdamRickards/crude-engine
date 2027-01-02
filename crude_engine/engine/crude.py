"""
crude.py — CRUDE layer: strict, bidirectional, finite, traced wire-to-schema conversions.

Functions are the verbs (fixed set). YAML is the lookup (grows with new
syntaxes). CONVERTER_DOMAINS is the single source of truth for declared
domains, read by both the converters and the conformance test suite.

Layer: Engine (shared). Pure type converters — no protocol knowledge,
no feature logic, no filtering/deciding.
"""

import calendar
import datetime
import ipaddress
import math
import os
import re
import yaml


# ---------------------------------------------------------------------------
# Strict error & redaction
# ---------------------------------------------------------------------------

_SECRET_FIELD_TOKENS = (
    "password", "passwd", "secret", "auth_key", "priv_key",
    "community", "token", "credential", "passphrase",
)


def is_secret_field(field):
    """Return True if a field name holds secret material that must be redacted."""
    if not field:
        return False
    low = str(field).lower()
    return (
        any(tok in low for tok in _SECRET_FIELD_TOKENS)
        or low in ("key", "authkey", "privkey")
    )


def _redact_if_secret(val, field):
    return "[REDACTED]" if is_secret_field(field) else val


class WireConstraintError(ValueError):
    """Gate 3: a wire value violates the wire attr's declared range/constraints.

    Sibling of ConversionError (Gate 2). Passed up through Gate 2 and Gate 1 unchanged.
    direction: "ingress" (before send) or "egress" (device reply).
    """

    gate = 3

    def __init__(self, direction, field, wire_attr, value, constraint, detail):
        self.direction = direction
        self.field = field
        self.wire_attr = wire_attr
        self.value = _redact_if_secret(value, field) if not isinstance(value, (dict, list, tuple)) else value
        self.constraint = constraint
        self.detail = detail
        super().__init__(
            f"Gate 3 wire value rejected on {'write' if direction == 'ingress' else 'read'}: {detail}")


_NUMERIC_SYNTAXES = ("integer", "unsigned", "gauge", "counter", "timeticks", "vlanindex", "interfaceindex")


def _is_numeric_wire(wire_attr):
    wtype = str(wire_attr.get("type", "")).lower()
    if wtype:
        return wtype in ("integer", "int", "float", "number")
    syn = str(wire_attr.get("syntax", "")).lower()
    return any(tok in syn for tok in _NUMERIC_SYNTAXES)


def wire_constraint_violation(value, wire_attr, name):
    """Gate 3 range check. Returns (detail, constraint, offending_value) or None."""
    res = _wire_constraint_violation(value, wire_attr, name)
    return res


def wire_constraint_error(value, wire_attr, name):
    """Gate 3 range check. Returns an error string or None."""
    res = _wire_constraint_violation(value, wire_attr, name)
    return res[0] if res else None


def _wire_constraint_violation(value, wire_attr, name):
    """Gate 3 range check. Returns (detail, constraint, offending_value) or None.

    Numeric wire attrs: value must be numeric and within min/max.
    Other attrs keep the previous behaviour (non-numeric values are not range-checked).
    """
    validation = (wire_attr or {}).get("validation", {}) or {}
    if not validation or ("min" not in validation and "max" not in validation):
        return None
    if value is None:
        return None
    if isinstance(value, dict):
        for v in value.values():
            err = _wire_constraint_violation(v, wire_attr, name)
            if err:
                return err
        return None
    if isinstance(value, (list, tuple)):
        for v in value:
            err = _wire_constraint_violation(v, wire_attr, name)
            if err:
                return err
        return None
    try:
        num_val = float(value) if not isinstance(value, (int, float)) else value
    except (ValueError, TypeError):
        if _is_numeric_wire(wire_attr):
            c = {k: validation[k] for k in ("min", "max") if k in validation}
            return (f"'{name}': value {value!r} is not numeric for wire range", dict(c, numeric=True), value)
        return None
    if "min" in validation and num_val < validation["min"]:
        return (f"'{name}': value {value} below minimum {validation['min']}", {"min": validation["min"]}, value)
    if "max" in validation and num_val > validation["max"]:
        return (f"'{name}': value {value} above maximum {validation['max']}", {"max": validation["max"]}, value)
    return None


class ConversionError(ValueError):
    """Raised when a value lies outside a converter's declared domain."""

    def __init__(self, converter, direction, value, expected, field=None, reason=None):
        safe_val = _redact_if_secret(value, field)
        self.converter = converter
        self.direction = direction
        self.value = safe_val
        self.expected = expected
        self.field = field
        self.reason = reason
        fld = f" field={field!r}" if field else ""
        msg = f"{converter} ({direction}{fld}): rejected {safe_val!r}; expected {expected}"
        if reason:
            msg += f" ({reason})"
        super().__init__(msg)


def _reject(converter, direction, val, expected, ctx=None, reason=None):
    field = (ctx or {}).get("_field")
    raise ConversionError(converter, direction, val, expected, field=field, reason=reason)


# ---------------------------------------------------------------------------
# Declared finite / bounded domains (single source of truth)
# ---------------------------------------------------------------------------

INT_MIN = -(2 ** 63)
INT_MAX = (2 ** 64) - 1
FLOAT_MAX = 1e308
MAX_TEXT_LEN = 65535
MAX_OCTET_LEN = 65535
MAX_PORT_INDEX = 4096
EPOCH_MIN = 0
EPOCH_MAX = (2 ** 32) - 1
DATEANDTIME_YEAR_MIN = 1970
DATEANDTIME_YEAR_MAX = 9999

MIB_BOOL_WIRE_TRUE = frozenset({1, "1"})
MIB_BOOL_WIRE_FALSE = frozenset({2, "2"})

CLI_BOOL_TRUE = frozenset({
    "enabled", "enable", "true", "yes", "on", "active", "up",
    "monitored", "[x]", "1",
})
CLI_BOOL_FALSE = frozenset({
    "disabled", "disable", "false", "no", "off", "inactive", "down",
    "ignored", "[ ]", "2",
})

_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$")
_HEX_BYTE_RE = re.compile(r"^[0-9a-fA-F]{2}$")
_ISO_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def _domain_key(fn_name, args=None):
    """Canonical key into CONVERTER_DOMAINS for a (function, args) pair."""
    if not args:
        return fn_name
    key_items = tuple(sorted(args.items()))
    return (fn_name, key_items)


CONVERTER_DOMAINS = {
    "crude_boolean": {
        "kind": "enumerable",
        "wire_domain": "MIB TruthValue/EnabledStatus in {1, 2, '1', '2'}",
        "user_domain": "bool in {True, False} (or canonical wire token {1, 2, '1', '2'})",
        "valid_wire_samples": [1, 2],
        "valid_user_samples": [True, False],
        "invalid_wire_samples": [None, "", "0", 0, 3, "3", "disabled", "enabled", "invalid-999", True, False, [], {}],
        "invalid_user_samples": [None, "", "disabled", "enabled", "true", "false", "invalid-999", 0, 3, 1.5, [], {}],
    },
    ("crude_boolean", (("vocabulary", "cli"),)): {
        "kind": "enumerable",
        "wire_domain": "finite CLI polarity words (enabled/disabled, enable/disable, true/false, yes/no, on/off, active/inactive, up/down, monitored/ignored, [x]/[ ], 1/2)",
        "user_domain": "bool in {True, False}",
        "valid_wire_samples": ["true", "false"],
        "valid_user_samples": [True, False],
        "invalid_wire_samples": [None, "", "0", 0, 3, "invalid-999", "RSTP", "abc123", [], {}],
        "invalid_user_samples": [None, "", "enabled", "disabled", "invalid-999", 0, 1, 2, [], {}],
    },
    "crude_numeric": {
        "kind": "bounded",
        "wire_domain": f"decimal integer string or int in [{INT_MIN}, {INT_MAX}]",
        "user_domain": f"int (or strict integer string) in [{INT_MIN}, {INT_MAX}]",
        "valid_wire_samples": ["0", "1", "42", "-7", "3999"],
        "valid_user_samples": [0, 1, 42, -7, 3999],
        "invalid_wire_samples": [None, "", "-", "12abc", "invalid-999", "1.5", True, False, [], {}],
        "invalid_user_samples": [None, "", "-", "12abc", "invalid-999", 1.5, float("nan"), float("inf"), True, False, [], {}, INT_MAX + 1],
    },
    ("crude_numeric", (("type", "float"),)): {
        "kind": "bounded",
        "wire_domain": f"finite decimal string or number in [{-FLOAT_MAX}, {FLOAT_MAX}]",
        "user_domain": f"finite float or int in [{-FLOAT_MAX}, {FLOAT_MAX}]",
        "valid_wire_samples": ["0.0", "1.5", "-3.25", "42.0"],
        "valid_user_samples": [0.0, 1.5, -3.25, 42.0],
        "invalid_wire_samples": [None, "", "nan", "inf", "12abc", "invalid-999", True, False, [], {}],
        "invalid_user_samples": [None, "", "invalid-999", float("nan"), float("inf"), float("-inf"), True, False, [], {}],
    },
    "crude_text": {
        "kind": "bounded",
        "wire_domain": f"space-separated hex bytes or UTF-8 str (len <= {MAX_TEXT_LEN})",
        "user_domain": f"str (UTF-8 len <= {MAX_TEXT_LEN})",
        "valid_wire_samples": ["", "63 72 75 64 65 74 65 73 74 31", "68 69"],
        "valid_user_samples": ["", "crudetest1", "hi", "-"],
        "invalid_wire_samples": [None, True, False, 123, 1.5, [], {}],
        "invalid_user_samples": [None, True, False, 123, 1.5, [], {}, "a" * (MAX_TEXT_LEN + 1)],
    },
    ("crude_text", (("decode", False),)): {
        "kind": "bounded",
        "wire_domain": f"str or UTF-8 bytes (len <= {MAX_TEXT_LEN})",
        "user_domain": f"str (len <= {MAX_TEXT_LEN})",
        "valid_wire_samples": ["", "crudetest1", "-"],
        "valid_user_samples": ["", "crudetest1", "-"],
        "invalid_wire_samples": [None, True, False, 123, 1.5, [], {}],
        "invalid_user_samples": [None, True, False, 123, 1.5, [], {}, "a" * (MAX_TEXT_LEN + 1)],
    },
    "crude_timestamp": {
        "kind": "bounded",
        "wire_domain": f"UTC epoch int in [{EPOCH_MIN}, {EPOCH_MAX}]",
        "user_domain": "UTC ISO timestamp 'YYYY-MM-DD HH:MM:SS' within epoch bounds",
        "valid_wire_samples": [0, 1700000000, 1767225600],
        "valid_user_samples": ["1970-01-01 00:00:00", "2023-11-14 22:13:20", "2026-01-01 00:00:00"],
        "invalid_wire_samples": [None, "", -1, EPOCH_MAX + 1, "invalid-999", True, False, 1.5, [], {}],
        "invalid_user_samples": [None, "", "invalid-999", "2026-02-30 00:00:00", "1969-12-31 23:59:59", 1700000000, True, False, [], {}],
    },
    ("crude_timestamp", (("format", "dateandtime"),)): {
        "kind": "bounded",
        "wire_domain": f"RFC 2579 DateAndTime 8-byte (or 11-byte) hex string / bytes (year {DATEANDTIME_YEAR_MIN}..{DATEANDTIME_YEAR_MAX})",
        "user_domain": "UTC ISO timestamp 'YYYY-MM-DD HH:MM:SS'",
        "valid_wire_samples": ["07 b2 01 01 00 00 00 00", "07 ea 01 02 03 04 05 00"],
        "valid_user_samples": ["1970-01-01 00:00:00", "2026-01-02 03:04:05"],
        "invalid_wire_samples": [None, "", "07 ea 01", "zz zz 01 01 00 00 00 00", "07 ea 02 30 00 00 00 00", 123, True, [], {}],
        "invalid_user_samples": [None, "", "invalid-999", "2026-02-30 00:00:00", 1700000000, True, False, [], {}],
    },
    "crude_bits": {
        "kind": "enumerable",
        "wire_domain": "valid hex bitmask bytes over declared bit_map",
        "user_domain": "list of bit names declared in bit_map",
        "sample_ctx": {"bit_map": {0: "bit0", 1: "bit1", 7: "bit7"}},
        "valid_wire_samples": ["00", "80", "c0", "81"],
        "valid_user_samples": [[], ["bit0"], ["bit0", "bit1"], ["bit0", "bit7"]],
        "invalid_wire_samples": [None, "invalid-999", "zz", "20", 123, True, [], {}],
        "invalid_user_samples": [None, "bit0", ["unknown_bit"], [0], [True], 123, True, {}],
    },
    ("crude_bits", (("mode", "portlist"),)): {
        "kind": "bounded",
        "wire_domain": f"valid hex bitmask bytes for 1-based ports 1..{MAX_PORT_INDEX}",
        "user_domain": f"sorted list of int port indices in 1..{MAX_PORT_INDEX}",
        "valid_wire_samples": ["00", "80", "a1", "80 80"],
        "valid_user_samples": [[], [1], [1, 3, 8], [1, 9]],
        "invalid_wire_samples": [None, "invalid-999", "zz", 123, True, [], {}],
        "invalid_user_samples": [None, "1", [0], [-1], [MAX_PORT_INDEX + 1], ["1"], [True], [1.5], 123, True, {}],
    },
    "crude_octet": {
        "kind": "bounded",
        "wire_domain": f"valid space-separated hex bytes (0..{MAX_OCTET_LEN} bytes)",
        "user_domain": f"colon-separated lowercase hex string (0..{MAX_OCTET_LEN} bytes)",
        "valid_wire_samples": ["", "01", "aa bb cc dd ee ff"],
        "valid_user_samples": ["", "01", "aa:bb:cc:dd:ee:ff"],
        "invalid_wire_samples": [None, "zz", "invalid-999", "aa:bb:zz", 123, True, [], {}],
        "invalid_user_samples": [None, "zz:zz", "invalid-999", "g0:11", 123, True, [], {}],
    },
    ("crude_octet", (("expected_len", 6),)): {
        "kind": "bounded",
        "wire_domain": "exact 6 hex bytes (MAC/PhysAddress)",
        "user_domain": "colon-separated 6-byte lowercase hex string",
        "valid_wire_samples": ["00 00 5e 00 53 01", "aa bb cc dd ee ff"],
        "valid_user_samples": ["00:00:5e:00:53:01", "aa:bb:cc:dd:ee:ff"],
        "invalid_wire_samples": [None, "", "00 11", "00 11 22 33 44 55 66", "zz zz zz zz zz zz", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "00:11", "00:11:22:33:44:55:66", "zz:zz:zz:zz:zz:zz", "invalid-999", 123, True, [], {}],
    },
    "crude_address": {
        "kind": "bounded",
        "wire_domain": "4-byte (IPv4) or 16-byte (IPv6) space-separated hex bytes",
        "user_domain": "valid IPv4 or IPv6 address string",
        "valid_wire_samples": [
            "c0 00 02 16",
            "00 00 00 00",
            "20 01 0d b8 00 00 00 00 00 00 00 00 00 00 00 01",
        ],
        "valid_user_samples": ["192.0.2.22", "0.0.0.0", "2001:db8::1"],
        "invalid_wire_samples": [None, "", "c0 00 02", "zz zz zz zz", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "256.0.2.1", "999.1.1.1", "invalid-999", 123, True, [], {}],
    },
    ("crude_address", (("encoding", "dotted"),)): {
        "kind": "bounded",
        "wire_domain": "valid dotted-quad IPv4 string (or 4 hex bytes)",
        "user_domain": "valid dotted-quad IPv4 string",
        "valid_wire_samples": ["192.0.2.22", "0.0.0.0"],
        "valid_user_samples": ["192.0.2.22", "0.0.0.0"],
        "invalid_wire_samples": [None, "", "256.0.2.1", "2001:db8::1", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "256.0.2.1", "2001:db8::1", "invalid-999", 123, True, [], {}],
    },
    "crude_enum": {
        "kind": "enumerable",
        "wire_domain": "wire key declared in value_map (or strict integer token when no map)",
        "user_domain": "enum name declared in value_map (or strict integer token when no map)",
        "sample_ctx": {"map": "status", "_value_maps": {"status": {"1": "up", "2": "down"}}},
        "valid_wire_samples": ["1", "2"],
        "valid_user_samples": ["up", "down"],
        "invalid_wire_samples": [None, "", "999", "invalid-999", True, False, [], {}],
        "invalid_user_samples": [None, "", "unknown", "invalid-999", 1, True, False, [], {}],
    },
    ("crude_octet", (("expected_len", 2),)): {
        "kind": "bounded",
        "wire_domain": "2-byte hex-spaced or colon-hex string",
        "user_domain": "colon-separated 2-byte lowercase hex string",
        "valid_wire_samples": ["00 00", "01 23", "ff ff"],
        "valid_user_samples": ["00:00", "01:23", "ff:ff"],
        "invalid_wire_samples": [None, "", "00", "00 01 02", "zz zz", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "00", "00:01:02", "zz:zz", "invalid-999", 123, True, [], {}],
    },
    ("crude_octet", (("expected_len", 10),)): {
        "kind": "bounded",
        "wire_domain": "10-byte hex-spaced or colon-hex string",
        "user_domain": "colon-separated 10-byte lowercase hex string",
        "valid_wire_samples": [
            "00 00 00 00 00 00 00 00 00 00",
            "00 01 02 03 04 05 06 07 08 09",
            "ff ff ff ff ff ff ff ff ff ff",
        ],
        "valid_user_samples": [
            "00:00:00:00:00:00:00:00:00:00",
            "00:01:02:03:04:05:06:07:08:09",
            "ff:ff:ff:ff:ff:ff:ff:ff:ff:ff",
        ],
        "invalid_wire_samples": [None, "", "00 01", "zz zz zz zz zz zz zz zz zz zz", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "00:01", "zz:zz:zz:zz:zz:zz:zz:zz:zz:zz", "invalid-999", 123, True, [], {}],
    },
    ("crude_octet", (("expected_len", 14),)): {
        "kind": "bounded",
        "wire_domain": "14-byte hex-spaced or colon-hex string",
        "user_domain": "colon-separated 14-byte lowercase hex string",
        "valid_wire_samples": [
            "00 00 00 00 00 00 00 00 00 00 00 00 00 00",
            "00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d",
            "ff ff ff ff ff ff ff ff ff ff ff ff ff ff",
        ],
        "valid_user_samples": [
            "00:00:00:00:00:00:00:00:00:00:00:00:00:00",
            "00:01:02:03:04:05:06:07:08:09:0a:0b:0c:0d",
            "ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff",
        ],
        "invalid_wire_samples": [None, "", "00 01", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "00:01", "invalid-999", 123, True, [], {}],
    },
    ("crude_address", (("encoding", "ipv4z"),)): {
        "kind": "bounded",
        "wire_domain": "8-byte hex-spaced IPv4 + 4-byte big-endian zone index (RFC 4001)",
        "user_domain": "canonical 'ipv4%zone' string (zone 0..4294967295)",
        "valid_wire_samples": ["00 00 00 00 00 00 00 00", "c0 00 02 01 00 00 00 01", "ff ff ff ff ff ff ff ff"],
        "valid_user_samples": ["0.0.0.0%0", "192.0.2.1%1", "255.255.255.255%4294967295"],
        "invalid_wire_samples": [None, "", "c0 00 02 01", "zz zz zz zz 00 00 00 00", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "192.0.2.1", "256.0.2.1%0", "192.0.2.1%-1", "192.0.2.1%4294967296", "192.0.2.1%01", "invalid-999", 123, True, [], {}],
    },
    ("crude_address", (("encoding", "ipv6z"),)): {
        "kind": "bounded",
        "wire_domain": "20-byte hex-spaced IPv6 + 4-byte big-endian zone index (RFC 4001)",
        "user_domain": "canonical 'ipv6%zone' string (zone 0..4294967295)",
        "valid_wire_samples": [
            "00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00",
            "20 01 0d b8 00 00 00 00 00 00 00 00 00 00 00 01 00 00 00 02",
        ],
        "valid_user_samples": ["::%0", "2001:db8::1%2"],
        "invalid_wire_samples": [None, "", "c0 00 02 01", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "2001:db8::1", "192.0.2.1%0", "2001:db8::1%-1", "2001:db8::1%4294967296", "2001:db8::1%01", "invalid-999", 123, True, [], {}],
    },
    "crude_oid": {
        "kind": "bounded",
        "wire_domain": "dotted numeric OID string (2..128 arcs, each 0..4294967295, RFC 2578)",
        "user_domain": "dotted numeric OID string (2..128 arcs, each 0..4294967295, RFC 2578)",
        "valid_wire_samples": ["0.0", "1.3.6.1.2.1.1.1.0", "1.3.6.1.4.1.8072.3.2.10", "2.100.3"],
        "valid_user_samples": ["0.0", "1.3.6.1.2.1.1.1.0", "1.3.6.1.4.1.8072.3.2.10", "2.100.3"],
        "invalid_wire_samples": [None, "", "1", ".1.3.6", "1.3.6.", "1..3", "1.03.6", "1.-3.6", "1.3.abc", "1.4294967296", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "1", ".1.3.6", "1.3.6.", "1..3", "1.03.6", "1.-3.6", "1.3.abc", "1.4294967296", "invalid-999", 123, True, [], {}],
    },
    "crude_taddress": {
        "kind": "bounded",
        "wire_domain": "6-byte space-separated hex (4-byte IPv4 + 2-byte big-endian UDP/TCP port 0..65535)",
        "user_domain": "'ipv4:port' string (port 0..65535), or 'ipv4' with ctx['port']",
        "valid_wire_samples": ["c0 00 02 1e 00 a2", "c0 00 02 01 02 02"],
        "valid_user_samples": ["192.0.2.30:162", "192.0.2.1:514"],
        "invalid_wire_samples": [None, "", "c0 00 02 1e", "zz zz zz zz 00 a2", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "", "192.0.2.30", "256.0.2.30:162", "192.0.2.30:70000", "192.0.2.30:-1", "invalid-999", 123, True, [], {}],
    },
    ("crude_octet", (("allow_empty", True), ("expected_len", 6))): {
        "kind": "bounded",
        "wire_domain": "6 hex bytes, or empty (PhysAddress with no address)",
        "user_domain": "colon-separated 6-byte lowercase hex string, or empty",
        "valid_wire_samples": ["", "00 00 5e 00 53 01", "aa bb cc dd ee ff"],
        "valid_user_samples": ["", "00:00:5e:00:53:01", "aa:bb:cc:dd:ee:ff"],
        "invalid_wire_samples": [None, "00 11", "00 11 22 33 44 55 66", "zz zz zz zz zz zz", "invalid-999", 123, True, [], {}],
        "invalid_user_samples": [None, "00:11", "00:11:22:33:44:55:66", "zz:zz:zz:zz:zz:zz", "invalid-999", 123, True, [], {}],
    },
    ("to_port_name", (("allow_zero", True),)): {
        "kind": "enumerable",
        "wire_domain": "ifIndex key declared in ifindex_map, or 0 (no interface)",
        "user_domain": "port name value declared in ifindex_map, or 0 (no interface)",
        "sample_ctx": {"ifindex_map": {"1": "1/1", "3": "1/3"}},
        "valid_wire_samples": [0, 1, 3],
        "valid_user_samples": [0, "1/1", "1/3"],
        "invalid_wire_samples": [None, "", 999, 3.75, "invalid-999", True, False, [], {}],
        "invalid_user_samples": [None, "", "9/9", 999, 3.75, "invalid-999", True, False, [], {}],
    },
    "to_port_name": {
        "kind": "enumerable",
        "wire_domain": "ifIndex key declared in ifindex_map",
        "user_domain": "port name value declared in ifindex_map",
        "sample_ctx": {"ifindex_map": {"1": "1/1", "3": "1/3"}},
        "valid_wire_samples": [1, 3],
        "valid_user_samples": ["1/1", "1/3"],
        "invalid_wire_samples": [None, "", 0, 999, 3.75, "invalid-999", True, False, [], {}],
        "invalid_user_samples": [None, "", "9/9", 999, 0, 3.75, "invalid-999", True, False, [], {}],
    },
}


def get_domain_spec(fn_name, args=None):
    """Look up the declared domain spec for a converter + args, or None."""
    key = _domain_key(fn_name, args)
    if key in CONVERTER_DOMAINS:
        return CONVERTER_DOMAINS[key]
    return None


# ---------------------------------------------------------------------------
# Strict internal parsing helpers
# ---------------------------------------------------------------------------

def _strict_hex_bytes(val, converter, direction, expected, ctx=None, allow_colon=False):
    """Parse strict bytes / hex-spaced / 0x-hex (and optional colon-hex) into bytes."""
    if isinstance(val, bool) or val is None:
        _reject(converter, direction, val, expected, ctx)
    if isinstance(val, (bytes, bytearray)):
        return bytes(val)
    if not isinstance(val, str):
        _reject(converter, direction, val, expected, ctx)
    s = val.strip()
    if s == "":
        return b""
    if s.startswith(("0x", "0X")):
        hex_part = s[2:]
        if not hex_part or len(hex_part) % 2 != 0:
            _reject(converter, direction, val, expected, ctx, "odd or empty 0x hex")
        try:
            return bytes.fromhex(hex_part)
        except ValueError:
            _reject(converter, direction, val, expected, ctx, "invalid hex")
    if allow_colon and ":" in s:
        parts = s.split(":")
        if not all(_HEX_BYTE_RE.match(p) for p in parts):
            _reject(converter, direction, val, expected, ctx, "invalid colon hex")
        return bytes(int(p, 16) for p in parts)
    parts = s.split()
    if not parts or not all(_HEX_BYTE_RE.match(p) for p in parts):
        _reject(converter, direction, val, expected, ctx, "invalid hex octets")
    return bytes(int(p, 16) for p in parts)


def _format_hex_spaced(raw):
    return " ".join(f"{b:02x}" for b in raw)


# ---------------------------------------------------------------------------
# CRUDE Bidirectional Primitives
# ---------------------------------------------------------------------------

def crude_boolean(val, ctx=None, vocabulary="mib"):
    """Strict bidirectional boolean.

    vocabulary="mib" (default):
      egress:  {1, 2, '1', '2'} (or ctx['bool_map']) -> True/False
      ingress: {True, False} (or canonical wire tokens {1, 2, '1', '2'}) -> 1/2
    vocabulary="cli" (SSH wire_type_defaults):
      egress:  finite CLI polarity words -> True/False
      ingress: {True, False} -> True/False
    """
    direction = (ctx or {}).get("_direction", "egress")
    if vocabulary == "cli":
        spec = CONVERTER_DOMAINS[_domain_key("crude_boolean", {"vocabulary": "cli"})]
        if direction == "ingress":
            if isinstance(val, bool):
                return val
            _reject("crude_boolean", direction, val, spec["user_domain"], ctx)
        if val is None or isinstance(val, (list, dict, bytes, bytearray, float)):
            _reject("crude_boolean", direction, val, spec["wire_domain"], ctx)
        if isinstance(val, bool):
            return val
        if isinstance(val, int):
            if val == 1:
                return True
            if val == 2:
                return False
            _reject("crude_boolean", direction, val, spec["wire_domain"], ctx)
        if not isinstance(val, str):
            _reject("crude_boolean", direction, val, spec["wire_domain"], ctx)
        custom_map = (ctx or {}).get("bool_map")
        s = val.strip()
        if custom_map:
            if s in custom_map:
                return bool(custom_map[s])
            if s.lower() in custom_map:
                return bool(custom_map[s.lower()])
        low = s.lower()
        if low in CLI_BOOL_TRUE:
            return True
        if low in CLI_BOOL_FALSE:
            return False
        _reject("crude_boolean", direction, val, spec["wire_domain"], ctx)

    if vocabulary != "mib":
        _reject("crude_boolean", direction, val, "vocabulary in {'mib', 'cli'}", ctx)

    spec = CONVERTER_DOMAINS["crude_boolean"]
    if direction == "ingress":
        if isinstance(val, bool):
            return 1 if val else 2
        if isinstance(val, int) and val in (1, 2):
            return val
        if isinstance(val, str) and val.strip() in ("1", "2"):
            return int(val.strip())
        _reject("crude_boolean", direction, val, spec["user_domain"], ctx)

    custom_map = (ctx or {}).get("bool_map")
    if custom_map and not isinstance(val, (bool, list, dict)) and val is not None:
        key = str(val).strip()
        if key in custom_map:
            return bool(custom_map[key])
        if key.lower() in custom_map:
            return bool(custom_map[key.lower()])
    if isinstance(val, bool) or val is None:
        _reject("crude_boolean", direction, val, spec["wire_domain"], ctx)
    if isinstance(val, int):
        if val == 1:
            return True
        if val == 2:
            return False
        _reject("crude_boolean", direction, val, spec["wire_domain"], ctx)
    if isinstance(val, str):
        s = val.strip()
        if s == "1":
            return True
        if s == "2":
            return False
    _reject("crude_boolean", direction, val, spec["wire_domain"], ctx)


def crude_numeric(val, ctx=None, **kwargs):
    """Strict bidirectional numeric: wire decimal string <-> int/float."""
    direction = (ctx or {}).get("_direction", "egress")
    hints = dict(ctx or {})
    hints.update(kwargs)
    is_float = hints.get("type") == "float"
    spec = CONVERTER_DOMAINS[
        _domain_key("crude_numeric", {"type": "float"}) if is_float else "crude_numeric"
    ]

    if isinstance(val, bool) or val is None or isinstance(val, (list, dict, bytes, bytearray)):
        expected = spec["user_domain"] if direction == "ingress" else spec["wire_domain"]
        _reject("crude_numeric", direction, val, expected, ctx)

    if direction == "ingress":
        if is_float:
            if isinstance(val, int):
                try:
                    num = float(val)
                except OverflowError:
                    _reject("crude_numeric", direction, val, spec["user_domain"], ctx)
                if not math.isfinite(num) or abs(num) > FLOAT_MAX:
                    _reject("crude_numeric", direction, val, spec["user_domain"], ctx)
                return str(val)
            if isinstance(val, float):
                if not math.isfinite(val) or abs(val) > FLOAT_MAX:
                    _reject("crude_numeric", direction, val, spec["user_domain"], ctx)
                return str(val)
            if isinstance(val, str):
                s = val.strip()
                if not _FLOAT_RE.match(s):
                    _reject("crude_numeric", direction, val, spec["user_domain"], ctx)
                num = float(s)
                if not math.isfinite(num) or abs(num) > FLOAT_MAX:
                    _reject("crude_numeric", direction, val, spec["user_domain"], ctx)
                return str(num)
            _reject("crude_numeric", direction, val, spec["user_domain"], ctx)

        if isinstance(val, int):
            if val < INT_MIN or val > INT_MAX:
                _reject("crude_numeric", direction, val, spec["user_domain"], ctx)
            return str(val)
        if isinstance(val, str):
            s = val.strip()
            if not _INT_RE.match(s):
                _reject("crude_numeric", direction, val, spec["user_domain"], ctx)
            iv = int(s)
            if iv < INT_MIN or iv > INT_MAX:
                _reject("crude_numeric", direction, val, spec["user_domain"], ctx)
            return str(iv)
        _reject("crude_numeric", direction, val, spec["user_domain"], ctx)

    # Egress
    scale = hints.get("scale", 1.0)
    offset = hints.get("offset", 0.0)
    if is_float:
        if isinstance(val, (int, float)):
            try:
                raw = float(val)
            except OverflowError:
                _reject("crude_numeric", direction, val, spec["wire_domain"], ctx)
        elif isinstance(val, str):
            s = val.strip()
            if not _FLOAT_RE.match(s):
                _reject("crude_numeric", direction, val, spec["wire_domain"], ctx)
            raw = float(s)
        else:
            _reject("crude_numeric", direction, val, spec["wire_domain"], ctx)
        if not math.isfinite(raw) or abs(raw) > FLOAT_MAX:
            _reject("crude_numeric", direction, val, spec["wire_domain"], ctx)
        result = (raw * scale) + offset
        if not math.isfinite(result) or abs(result) > FLOAT_MAX:
            _reject("crude_numeric", direction, val, spec["wire_domain"], ctx)
        return float(result)

    if isinstance(val, int):
        raw_int = val
    elif isinstance(val, float):
        if not math.isfinite(val) or not val.is_integer():
            _reject("crude_numeric", direction, val, spec["wire_domain"], ctx)
        raw_int = int(val)
    elif isinstance(val, str):
        s = val.strip()
        if not _INT_RE.match(s):
            _reject("crude_numeric", direction, val, spec["wire_domain"], ctx)
        raw_int = int(s)
    else:
        _reject("crude_numeric", direction, val, spec["wire_domain"], ctx)

    if raw_int < INT_MIN or raw_int > INT_MAX:
        _reject("crude_numeric", direction, val, spec["wire_domain"], ctx)
    if scale != 1.0 or offset != 0.0:
        return int((raw_int * scale) + offset)
    return raw_int


def _decode_text_octets(raw, direction, expected, ctx):
    try:
        return raw.decode("utf-8", errors="surrogateescape")
    except UnicodeDecodeError:
        _reject("crude_text", direction, _format_hex_spaced(raw), expected, ctx, "octets are not valid UTF-8")


def crude_text(val, ctx=None, **kwargs):
    """Strict bidirectional text: wire hex-spaced bytes (or plain text) <-> str."""
    decode = kwargs.get("decode", True)
    direction = (ctx or {}).get("_direction", "egress")
    spec = CONVERTER_DOMAINS[
        "crude_text" if decode else _domain_key("crude_text", {"decode": False})
    ]

    if direction == "ingress":
        if not isinstance(val, str):
            _reject("crude_text", direction, val, spec["user_domain"], ctx)
        encoded = val.encode("utf-8", errors="surrogateescape")
        if len(encoded) > MAX_TEXT_LEN:
            _reject("crude_text", direction, val, spec["user_domain"], ctx, "exceeds max length")
        if not decode:
            return val
        if val == "":
            return ""
        return _format_hex_spaced(encoded)

    if isinstance(val, (bytes, bytearray)):
        if len(val) > MAX_TEXT_LEN:
            _reject("crude_text", direction, val, spec["wire_domain"], ctx, "exceeds max length")
        s = _decode_text_octets(bytes(val), direction, spec["wire_domain"], ctx)
    elif isinstance(val, str):
        if len(val) > MAX_TEXT_LEN * 3:
            _reject("crude_text", direction, val, spec["wire_domain"], ctx, "exceeds max length")
        if decode:
            parts = val.strip().split()
            if parts and all(_HEX_BYTE_RE.match(p) for p in parts):
                raw = bytes(int(p, 16) for p in parts)
                if len(raw) > MAX_TEXT_LEN:
                    _reject("crude_text", direction, val, spec["wire_domain"], ctx, "exceeds max length")
                s = _decode_text_octets(raw, direction, spec["wire_domain"], ctx)
            else:
                if len(val.encode("utf-8")) > MAX_TEXT_LEN:
                    _reject("crude_text", direction, val, spec["wire_domain"], ctx, "exceeds max length")
                s = val
        else:
            if len(val.encode("utf-8")) > MAX_TEXT_LEN:
                _reject("crude_text", direction, val, spec["wire_domain"], ctx, "exceeds max length")
            s = val.strip().strip("\x00\x07")
    else:
        _reject("crude_text", direction, val, spec["wire_domain"], ctx)

    case = (ctx or {}).get("case", "")
    if case == "lower":
        return s.lower()
    if case == "upper":
        return s.upper()
    return s


_DATEANDTIME_USER_RE = re.compile(
    r"^(?P<base>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"
    r"(?:\.(?P<deci>\d{1,3})(?:(?P<sign>[+-])(?P<oh>\d{2}):(?P<om>\d{2}))?)?$"
)


def crude_timestamp(val, ctx=None, format="epoch"):
    """Strict bidirectional timestamp: wire epoch / RFC 2579 DateAndTime <-> ISO string."""
    direction = (ctx or {}).get("_direction", "egress")
    if format == "dateandtime":
        spec = CONVERTER_DOMAINS[_domain_key("crude_timestamp", {"format": "dateandtime"})]
        if direction == "ingress":
            m = _DATEANDTIME_USER_RE.match(val) if isinstance(val, str) else None
            if not m:
                _reject("crude_timestamp", direction, val, spec["user_domain"], ctx)
            try:
                dt = datetime.datetime.strptime(m.group("base"), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                _reject("crude_timestamp", direction, val, spec["user_domain"], ctx, "invalid calendar date")
            if not (DATEANDTIME_YEAR_MIN <= dt.year <= DATEANDTIME_YEAR_MAX):
                _reject("crude_timestamp", direction, val, spec["user_domain"], ctx, "year out of range")
            deci = int(m.group("deci")) if m.group("deci") is not None else 0
            raw = bytes([
                (dt.year >> 8) & 0xFF, dt.year & 0xFF,
                dt.month, dt.day, dt.hour, dt.minute, dt.second, deci,
            ])
            if m.group("sign") is not None:
                raw += bytes([ord(m.group("sign")), int(m.group("oh")), int(m.group("om"))])
            return _format_hex_spaced(raw)

        raw = _strict_hex_bytes(val, "crude_timestamp", direction, spec["wire_domain"], ctx)
        if len(raw) not in (8, 11):
            _reject("crude_timestamp", direction, val, spec["wire_domain"], ctx, f"got {len(raw)} bytes")
        year = (raw[0] << 8) | raw[1]
        month, day, hour, minute, second, deci = raw[2], raw[3], raw[4], raw[5], raw[6], raw[7]
        if not (DATEANDTIME_YEAR_MIN <= year <= DATEANDTIME_YEAR_MAX):
            _reject("crude_timestamp", direction, val, spec["wire_domain"], ctx, "year out of range")
        try:
            dt = datetime.datetime(year, month, day, hour, minute, second)
        except ValueError:
            _reject("crude_timestamp", direction, val, spec["wire_domain"], ctx, "invalid calendar date")
        out = dt.strftime("%Y-%m-%d %H:%M:%S")
        if len(raw) == 11:
            sign = chr(raw[8])
            if sign not in ("+", "-"):
                _reject("crude_timestamp", direction, val, spec["wire_domain"], ctx, "UTC direction not '+' or '-'")
            out += f".{deci}{sign}{raw[9]:02d}:{raw[10]:02d}"
        elif deci:
            out += f".{deci}"
        return out

    if format != "epoch":
        _reject("crude_timestamp", direction, val, "format in {'epoch', 'dateandtime'}", ctx)

    spec = CONVERTER_DOMAINS["crude_timestamp"]
    if direction == "ingress":
        if not isinstance(val, str) or not _ISO_TS_RE.match(val):
            _reject("crude_timestamp", direction, val, spec["user_domain"], ctx)
        try:
            dt = datetime.datetime.strptime(val, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            _reject("crude_timestamp", direction, val, spec["user_domain"], ctx, "invalid calendar date")
        ts = int(calendar.timegm(dt.timetuple()))
        if ts < EPOCH_MIN or ts > EPOCH_MAX:
            _reject("crude_timestamp", direction, val, spec["user_domain"], ctx, "epoch out of range")
        return ts

    if isinstance(val, bool) or val is None or isinstance(val, (float, list, dict, bytes, bytearray)):
        _reject("crude_timestamp", direction, val, spec["wire_domain"], ctx)
    if isinstance(val, str):
        s = val.strip()
        if _ISO_TS_RE.match(s):
            try:
                dt = datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                _reject("crude_timestamp", direction, val, spec["wire_domain"], ctx, "invalid calendar date")
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        if not _INT_RE.match(s):
            _reject("crude_timestamp", direction, val, spec["wire_domain"], ctx)
        ts = int(s)
    elif isinstance(val, int):
        ts = val
    else:
        _reject("crude_timestamp", direction, val, spec["wire_domain"], ctx)

    if ts < EPOCH_MIN or ts > EPOCH_MAX:
        _reject("crude_timestamp", direction, val, spec["wire_domain"], ctx, "epoch out of range")
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class _WireBits(list):
    """Decoded BITS/PortList that remembers the wire octet length."""
    def __init__(self, items, octet_len):
        super().__init__(items)
        self.octet_len = octet_len


def _bits_wire_len(val, needed):
    stored = getattr(val, "octet_len", None)
    if isinstance(stored, int) and stored > needed:
        return stored
    return needed


def crude_bits(val, ctx=None, **kwargs):
    """Strict bidirectional BITS: wire hex octets <-> list of bit names or 1-based port indices."""
    mode = kwargs.get("mode")
    direction = (ctx or {}).get("_direction", "egress")

    if mode == "portlist":
        spec = CONVERTER_DOMAINS[_domain_key("crude_bits", {"mode": "portlist"})]
        if direction == "ingress":
            if not isinstance(val, list):
                _reject("crude_bits", direction, val, spec["user_domain"], ctx)
            ports = []
            for p in val:
                if isinstance(p, bool) or not isinstance(p, int) or p < 1 or p > MAX_PORT_INDEX:
                    _reject("crude_bits", direction, val, spec["user_domain"], ctx, f"invalid port {p!r}")
                ports.append(p)
            if not ports and getattr(val, "octet_len", None) is None:
                return "00"
            needed = (max(ports) + 7) // 8 if ports else 0
            result = bytearray(_bits_wire_len(val, needed))
            for port in ports:
                bit_num = port - 1
                result[bit_num // 8] |= (0x80 >> (bit_num % 8))
            return _format_hex_spaced(result)

        octets = _strict_hex_bytes(val, "crude_bits", direction, spec["wire_domain"], ctx)
        if len(octets) * 8 > MAX_PORT_INDEX:
            _reject("crude_bits", direction, val, spec["wire_domain"], ctx, "exceeds max port count")
        return _WireBits([
            byte_idx * 8 + bit_idx + 1
            for byte_idx, byte_val in enumerate(octets)
            for bit_idx in range(8)
            if byte_val & (0x80 >> bit_idx)
        ], len(octets))

    if mode is not None:
        _reject("crude_bits", direction, val, "mode in {None, 'portlist'}", ctx)

    spec = CONVERTER_DOMAINS["crude_bits"]
    hints = ctx or {}
    bit_map = hints.get("bit_map", {})
    if isinstance(bit_map, str):
        vmaps = hints.get("_value_maps", {})
        bit_map = vmaps.get(bit_map, {})
    bit_map = {int(k): v for k, v in bit_map.items()} if bit_map else {}

    if direction == "ingress":
        if not isinstance(val, list):
            _reject("crude_bits", direction, val, spec["user_domain"], ctx)
        name_to_bit = {v: k for k, v in bit_map.items()}
        max_bit = max(name_to_bit.values()) if name_to_bit else 0
        needed = (max_bit // 8) + 1
        if not val and getattr(val, "octet_len", None) is not None:
            needed = 0
        result = bytearray(_bits_wire_len(val, needed))
        for name in val:
            if not isinstance(name, str) or name not in name_to_bit:
                _reject("crude_bits", direction, val, spec["user_domain"], ctx, f"unknown bit {name!r}")
            bit_num = name_to_bit[name]
            result[bit_num // 8] |= (0x80 >> (bit_num % 8))
        return _format_hex_spaced(result)

    octets = _strict_hex_bytes(val, "crude_bits", direction, spec["wire_domain"], ctx)
    out = []
    for byte_idx, byte_val in enumerate(octets):
        for bit_idx in range(8):
            if byte_val & (0x80 >> bit_idx):
                pos = byte_idx * 8 + bit_idx
                if bit_map:
                    if pos not in bit_map:
                        _reject("crude_bits", direction, val, spec["wire_domain"], ctx, f"undeclared bit {pos}")
                    out.append(bit_map[pos])
                else:
                    out.append(pos)
    return _WireBits(out, len(octets))


def crude_octet(val, ctx=None, **kwargs):
    """Strict bidirectional octet: wire hex <-> colon-separated lowercase hex string."""
    direction = (ctx or {}).get("_direction", "egress")
    expected_len = kwargs.get("expected_len")
    allow_empty = bool(kwargs.get("allow_empty"))
    spec = CONVERTER_DOMAINS[
        _domain_key("crude_octet", {"expected_len": expected_len})
        if expected_len is not None and _domain_key("crude_octet", {"expected_len": expected_len}) in CONVERTER_DOMAINS
        else "crude_octet"
    ]
    domain_desc = spec["user_domain"] if direction == "ingress" else spec["wire_domain"]

    if direction == "ingress":
        if not isinstance(val, str):
            _reject("crude_octet", direction, val, domain_desc, ctx)
        raw = _strict_hex_bytes(val, "crude_octet", direction, domain_desc, ctx, allow_colon=True)
        if expected_len is not None and len(raw) != expected_len and not (allow_empty and len(raw) == 0):
            _reject("crude_octet", direction, val, domain_desc, ctx, f"expected {expected_len} bytes, got {len(raw)}")
        if len(raw) > MAX_OCTET_LEN:
            _reject("crude_octet", direction, val, domain_desc, ctx, "exceeds max length")
        return _format_hex_spaced(raw)

    raw = _strict_hex_bytes(val, "crude_octet", direction, domain_desc, ctx, allow_colon=True)
    if expected_len is not None and len(raw) != expected_len and not (allow_empty and len(raw) == 0):
        _reject("crude_octet", direction, val, domain_desc, ctx, f"expected {expected_len} bytes, got {len(raw)}")
    if len(raw) > MAX_OCTET_LEN:
        _reject("crude_octet", direction, val, domain_desc, ctx, "exceeds max length")
    return ":".join(f"{b:02x}" for b in raw)


def crude_address(val, ctx=None, encoding=None):
    """Strict bidirectional network address: wire hex / dotted quad <-> canonical IP string."""
    direction = (ctx or {}).get("_direction", "egress")
    if encoding == "dotted":
        spec = CONVERTER_DOMAINS[_domain_key("crude_address", {"encoding": "dotted"})]
        if direction == "ingress":
            if not isinstance(val, str):
                _reject("crude_address", direction, val, spec["user_domain"], ctx)
            try:
                addr = ipaddress.IPv4Address(val.strip())
            except ipaddress.AddressValueError:
                _reject("crude_address", direction, val, spec["user_domain"], ctx)
            return str(addr)

        if isinstance(val, (bytes, bytearray)):
            if len(val) != 4:
                _reject("crude_address", direction, val, spec["wire_domain"], ctx)
            return str(ipaddress.IPv4Address(bytes(val)))
        if isinstance(val, str):
            s = val.strip()
            parts = s.split()
            if len(parts) == 4 and all(_HEX_BYTE_RE.match(p) for p in parts):
                return str(ipaddress.IPv4Address(bytes(int(p, 16) for p in parts)))
            try:
                return str(ipaddress.IPv4Address(s))
            except ipaddress.AddressValueError:
                _reject("crude_address", direction, val, spec["wire_domain"], ctx)
        _reject("crude_address", direction, val, spec["wire_domain"], ctx)

    if encoding in ("ipv4z", "ipv6z"):
        spec = CONVERTER_DOMAINS[_domain_key("crude_address", {"encoding": encoding})]
        ip_len = 4 if encoding == "ipv4z" else 16
        ip_cls = ipaddress.IPv4Address if encoding == "ipv4z" else ipaddress.IPv6Address
        total_len = ip_len + 4
        if direction == "ingress":
            if not isinstance(val, str) or "%" not in val:
                _reject("crude_address", direction, val, spec["user_domain"], ctx)
            ip_part, zone_part = val.strip().rsplit("%", 1)
            if not re.match(r"^(?:0|[1-9][0-9]*)$", zone_part):
                _reject("crude_address", direction, val, spec["user_domain"], ctx, "invalid zone index")
            zone = int(zone_part)
            if zone > 0xFFFFFFFF:
                _reject("crude_address", direction, val, spec["user_domain"], ctx, "zone index out of uint32")
            try:
                addr = ip_cls(ip_part)
            except ipaddress.AddressValueError:
                _reject("crude_address", direction, val, spec["user_domain"], ctx, "invalid address")
            return _format_hex_spaced(addr.packed + zone.to_bytes(4, "big"))
        raw = _strict_hex_bytes(val, "crude_address", direction, spec["wire_domain"], ctx)
        if len(raw) != total_len:
            _reject("crude_address", direction, val, spec["wire_domain"], ctx, f"expected {total_len} bytes, got {len(raw)}")
        addr = ip_cls(raw[:ip_len])
        zone = int.from_bytes(raw[ip_len:], "big")
        return f"{addr}%{zone}"

    if encoding is not None:
        _reject("crude_address", direction, val, "encoding in {None, 'dotted', 'ipv4z', 'ipv6z'}", ctx)

    spec = CONVERTER_DOMAINS["crude_address"]
    if direction == "ingress":
        if not isinstance(val, str):
            _reject("crude_address", direction, val, spec["user_domain"], ctx)
        try:
            addr = ipaddress.ip_address(val.strip())
        except ValueError:
            _reject("crude_address", direction, val, spec["user_domain"], ctx)
        return _format_hex_spaced(addr.packed)

    if isinstance(val, (bytes, bytearray)):
        if len(val) not in (4, 16):
            _reject("crude_address", direction, val, spec["wire_domain"], ctx)
        return str(ipaddress.ip_address(bytes(val)))
    if isinstance(val, str):
        s = val.strip()
        parts = s.split()
        if len(parts) in (4, 16) and all(_HEX_BYTE_RE.match(p) for p in parts):
            return str(ipaddress.ip_address(bytes(int(p, 16) for p in parts)))
        try:
            return str(ipaddress.ip_address(s))
        except ValueError:
            _reject("crude_address", direction, val, spec["wire_domain"], ctx)
    _reject("crude_address", direction, val, spec["wire_domain"], ctx)



def value_map_duplicates(vmap):
    """Return {target_key: [source_keys]} for any non-bijective targets in vmap (excluding 'default')."""
    seen = {}
    for k, v in vmap.items():
        if k == "default":
            continue
        hv = tuple(v) if isinstance(v, list) else v
        tkey = (type(v) is bool, hv)
        seen.setdefault(tkey, []).append(str(k))
    return {tkey[1]: keys for tkey, keys in seen.items() if len(keys) > 1}


def is_value_map_bijective(vmap):
    """True iff vmap is a non-empty dict with no 'default' fallback and no duplicate target values."""
    if not isinstance(vmap, dict) or not vmap or "default" in vmap:
        return False
    return not value_map_duplicates(vmap)


def _record_value_map(ctx, map_name, direction, field, val, out=None, error=None):
    trace = (ctx or {}).get("_trace")
    if trace is None:
        return
    ev = {
        "gate": 2,
        "check": "value_map",
        "map": map_name or "inline",
        "direction": direction,
        "field": field,
        "input": "[REDACTED]" if is_secret_field(field) else val,
        "result": "fail" if error is not None else "pass",
    }
    if error is not None:
        ev["error"] = str(error)
    else:
        ev["output"] = "[REDACTED]" if is_secret_field(field) else out
    trace.append(ev)


def apply_value_map(val, vmap, direction="egress", ctx=None, map_name="", strict=True):
    """Strict bidirectional per-protocol value_map lookup with Gate 2 trace."""
    conv_name = f"value_map:{map_name}" if map_name else "value_map"
    field = (ctx or {}).get("_field")
    if not isinstance(vmap, dict) or not vmap:
        err = ConversionError(conv_name, direction, val, "non-empty value_map", field=field)
        _record_value_map(ctx, map_name, direction, field, val, error=err)
        raise err

    if direction == "ingress":
        dups = value_map_duplicates(vmap)
        if dups or "default" in vmap:
            err = ConversionError(conv_name, direction, val, "bijective value_map", field=field,
                                  reason="non-bijective value_map cannot be reversed")
            _record_value_map(ctx, map_name, direction, field, val, error=err)
            raise err
        for k, v in vmap.items():
            if (type(val) is bool) == (type(v) is bool) and val == v:
                _record_value_map(ctx, map_name, direction, field, val, out=k)
                return k
        expected = f"value in {list(vmap.values())}"
        err = ConversionError(conv_name, direction, val, expected, field=field)
        _record_value_map(ctx, map_name, direction, field, val, error=err)
        raise err

    sval = str(val)
    if sval in vmap and sval != "default":
        out = vmap[sval]
        _record_value_map(ctx, map_name, direction, field, val, out=out)
        return out
    if isinstance(val, str):
        stripped = val.strip()
        if stripped in vmap and stripped != "default":
            out = vmap[stripped]
            _record_value_map(ctx, map_name, direction, field, val, out=out)
            return out
    if "default" in vmap:
        out = vmap["default"]
        _record_value_map(ctx, map_name, direction, field, val, out=out)
        return out
    if not strict:
        _record_value_map(ctx, map_name, direction, field, val, out=val)
        return val
    expected = f"wire key in {sorted(k for k in vmap.keys() if k != 'default')}"
    err = ConversionError(conv_name, direction, val, expected, field=field)
    _record_value_map(ctx, map_name, direction, field, val, error=err)
    raise err


def crude_enum(val, ctx=None):
    """Strict bidirectional enum: wire key <-> named string via value_map."""
    direction = (ctx or {}).get("_direction", "egress")
    spec = CONVERTER_DOMAINS["crude_enum"]
    hints = ctx or {}
    vmaps = hints.get("_value_maps", {})
    map_spec = hints.get("map") or hints.get("value_map") or ""
    if isinstance(map_spec, dict):
        vmap = map_spec
    elif isinstance(map_spec, str) and map_spec:
        vmap = vmaps.get(map_spec, {})
    else:
        vmap = {}

    if isinstance(val, bool) or val is None or isinstance(val, (float, list, dict, bytes, bytearray)):
        expected = spec["user_domain"] if direction == "ingress" else spec["wire_domain"]
        _reject("crude_enum", direction, val, expected, ctx)

    if direction == "ingress":
        if vmap:
            if not isinstance(val, str):
                _reject("crude_enum", direction, val, f"enum name in {sorted(set(vmap.values()))}", ctx)
            if not is_value_map_bijective(vmap):
                _reject("crude_enum", direction, val, "bijective value_map", ctx,
                        "non-bijective value_map cannot be reversed")
            reverse = {v: k for k, v in vmap.items()}
            if val not in reverse:
                _reject("crude_enum", direction, val, f"enum name in {sorted(reverse.keys())}", ctx)
            return str(reverse[val])
        if isinstance(val, int):
            return str(val)
        if isinstance(val, str) and _INT_RE.match(val.strip()):
            return val.strip()
        _reject("crude_enum", direction, val, spec["user_domain"], ctx)

    if vmap:
        key = str(val).strip()
        if key not in vmap:
            _reject("crude_enum", direction, val, f"wire key in {sorted(vmap.keys())}", ctx)
        return vmap[key]
    if isinstance(val, int):
        return str(val)
    if isinstance(val, str) and _INT_RE.match(val.strip()):
        return val.strip()
    _reject("crude_enum", direction, val, spec["wire_domain"], ctx)


_OID_ARC_RE = re.compile(r"^(?:0|[1-9][0-9]*)$")
OID_MAX_ARCS = 128
OID_ARC_MAX = 0xFFFFFFFF


def crude_oid(val, ctx=None):
    """Strict bidirectional OID: dotted numeric OID string (RFC 2578)."""
    direction = (ctx or {}).get("_direction", "egress")
    spec = CONVERTER_DOMAINS["crude_oid"]
    domain_desc = spec["user_domain"] if direction == "ingress" else spec["wire_domain"]
    if not isinstance(val, str) or not val or val != val.strip():
        _reject("crude_oid", direction, val, domain_desc, ctx)
    arcs = val.split(".")
    if len(arcs) < 2 or len(arcs) > OID_MAX_ARCS:
        _reject("crude_oid", direction, val, domain_desc, ctx, f"arc count {len(arcs)} not in 2..{OID_MAX_ARCS}")
    for arc in arcs:
        if not _OID_ARC_RE.match(arc) or int(arc) > OID_ARC_MAX:
            _reject("crude_oid", direction, val, domain_desc, ctx, f"invalid arc {arc!r}")
    return val


def crude_taddress(val, ctx=None):
    """Strict bidirectional TAddress: 6-byte hex <-> 'ipv4:port' (or 'ipv4' with ctx['port'])."""
    direction = (ctx or {}).get("_direction", "egress")
    spec = CONVERTER_DOMAINS["crude_taddress"]

    if direction == "ingress":
        if not isinstance(val, str):
            _reject("crude_taddress", direction, val, spec["user_domain"], ctx)
        s = val.strip()
        if ":" in s:
            ip_part, port_part = s.rsplit(":", 1)
            if not _INT_RE.match(port_part):
                _reject("crude_taddress", direction, val, spec["user_domain"], ctx, "non-integer port")
            port = int(port_part)
        else:
            ip_part = s
            ctx_port = (ctx or {}).get("port")
            if ctx_port is None or isinstance(ctx_port, bool):
                _reject("crude_taddress", direction, val, spec["user_domain"], ctx, "missing port")
            if isinstance(ctx_port, int):
                port = ctx_port
            elif isinstance(ctx_port, str) and _INT_RE.match(ctx_port.strip()):
                port = int(ctx_port.strip())
            else:
                _reject("crude_taddress", direction, val, spec["user_domain"], ctx, "invalid ctx port")
        if port < 0 or port > 65535:
            _reject("crude_taddress", direction, val, spec["user_domain"], ctx, "port out of 0..65535")
        try:
            addr = ipaddress.IPv4Address(ip_part)
        except ipaddress.AddressValueError:
            _reject("crude_taddress", direction, val, spec["user_domain"], ctx, "invalid IPv4")
        raw = addr.packed + bytes([(port >> 8) & 0xFF, port & 0xFF])
        return _format_hex_spaced(raw)

    raw = _strict_hex_bytes(val, "crude_taddress", direction, spec["wire_domain"], ctx)
    if len(raw) != 6:
        _reject("crude_taddress", direction, val, spec["wire_domain"], ctx, f"expected 6 bytes, got {len(raw)}")
    ip = str(ipaddress.IPv4Address(raw[:4]))
    port = (raw[4] << 8) | raw[5]
    return f"{ip}:{port}"


def to_port_name(val, ctx=None, allow_zero=False):
    """Strict bidirectional ifIndex <-> port name via ifindex_map context."""
    direction = (ctx or {}).get("_direction", "egress")
    spec = CONVERTER_DOMAINS["to_port_name"]
    ifmap = (ctx or {}).get("ifindex_map", {})

    if isinstance(val, bool) or val is None or isinstance(val, (float, list, dict, bytes, bytearray)):
        expected = spec["user_domain"] if direction == "ingress" else spec["wire_domain"]
        _reject("to_port_name", direction, val, expected, ctx)

    if direction == "ingress":
        rev = {str(name): int(idx) for idx, name in ifmap.items()}
        if allow_zero and (val == 0 or (isinstance(val, str) and val.strip() == "0")):
            return 0
        if isinstance(val, int):
            if str(val) in ifmap:
                return val
            _reject("to_port_name", direction, val, f"port name in {sorted(rev.keys())}", ctx)
        if not isinstance(val, str) or not val.strip():
            _reject("to_port_name", direction, val, spec["user_domain"], ctx)
        s = val.strip()
        if s in rev:
            return rev[s]
        if _INT_RE.match(s) and s in ifmap:
            return int(s)
        _reject("to_port_name", direction, val, f"port name in {sorted(rev.keys())}", ctx)

    if isinstance(val, int):
        idx = val
    elif isinstance(val, str) and _INT_RE.match(val.strip()):
        idx = int(val.strip())
    else:
        _reject("to_port_name", direction, val, spec["wire_domain"], ctx)

    key = str(idx)
    if allow_zero and idx == 0:
        return 0
    if ifmap:
        if key not in ifmap:
            _reject("to_port_name", direction, val, f"ifIndex in {sorted(ifmap.keys())}", ctx)
        return ifmap[key]
    if idx < 0:
        _reject("to_port_name", direction, val, spec["wire_domain"], ctx)
    return key


# ---------------------------------------------------------------------------
# CRUDE Matrix — loaded from crude_matrix.yaml
# ---------------------------------------------------------------------------

def _load_matrix():
    """Load ({(syntax, schema_type): fn_or_tuple}, polarity_vocabularies)."""
    matrix_path = os.path.join(os.path.dirname(__file__), "crude_matrix.yaml")
    with open(matrix_path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    matrix = {}
    polarities = {}
    for syntax, type_map in raw.items():
        if syntax == "polarity_vocabularies" and isinstance(type_map, dict):
            for pname, pdef in type_map.items():
                if isinstance(pdef, dict):
                    t_val = pdef.get("true", pdef.get(True))
                    f_val = pdef.get("false", pdef.get(False))
                    if isinstance(t_val, str) and isinstance(f_val, str):
                        polarities[pname] = {True: t_val, False: f_val}
            continue
        if not isinstance(type_map, dict):
            continue
        for schema_type, entry in type_map.items():
            if isinstance(entry, dict):
                matrix[(syntax, schema_type)] = (entry["function"], entry.get("args", {}))
            else:
                matrix[(syntax, schema_type)] = entry
    return matrix, polarities


CRUDE_MATRIX, POLARITY_VOCABULARIES = _load_matrix()


# ---------------------------------------------------------------------------
# REGISTRY — tag name -> function
# ---------------------------------------------------------------------------

REGISTRY = {
    "crude_boolean": crude_boolean,
    "crude_numeric": crude_numeric,
    "crude_text": crude_text,
    "crude_timestamp": crude_timestamp,
    "crude_bits": crude_bits,
    "crude_octet": crude_octet,
    "crude_address": crude_address,
    "crude_enum": crude_enum,
    "crude_oid": crude_oid,
    "crude_taddress": crude_taddress,
    "to_port_name": to_port_name,
    # Legacy alias kept until wire YAML key_tag refs are regenerated
    "to_hex_decode": crude_text,
}


def _record_conversion(ctx, fn_name, direction, field, val, out=None, error=None):
    trace = ctx.get("_trace") if ctx else None
    conv_trace = ctx.get("_conversion_trace") if ctx else None
    if trace is None and conv_trace is None:
        return
    event = {
        "gate": 2,
        "step": "convert",
        "converter": fn_name,
        "direction": direction,
        "field": field,
        "input": _redact_if_secret(val, field),
        "result": "reject" if error is not None else "pass",
    }
    if error is not None:
        event["error"] = str(error)
    else:
        event["output"] = _redact_if_secret(out, field)
    if trace is not None:
        trace.append(event)
    if conv_trace is not None:
        conv_trace.append(event)


def resolve(tag, val, ctx=None, value_maps=None):
    """Master resolver — called by drivers for every value.

    tag can be:
      str   — function name, looked up in REGISTRY
      tuple — (function_name, args_dict) from CRUDE_MATRIX with args
    """
    args = {}
    if isinstance(tag, tuple):
        tag, args = tag[0], tag[1]
    func = REGISTRY.get(tag)
    if func:
        direction = (ctx or {}).get("_direction", "egress")
        field = (ctx or {}).get("_field")
        try:
            out = func(val, ctx, **args) if args else func(val, ctx)
        except ConversionError as exc:
            _record_conversion(ctx, tag, direction, field, val, error=exc)
            raise
        _record_conversion(ctx, tag, direction, field, val, out=out)
        return out
    if value_maps and tag in value_maps:
        vmap = value_maps[tag]
        direction = (ctx or {}).get("_direction", "egress")
        strict = not bool((ctx or {}).get("partial", False))
        return apply_value_map(val, vmap, direction=direction, ctx=ctx,
                               map_name=tag, strict=strict)
    return val


def to_bool(val, ctx=None):
    """Egress helper delegating to strict CLI-vocabulary crude_boolean."""
    return crude_boolean(val, ctx, vocabulary="cli")


def to_num(val, ctx=None):
    """Egress helper delegating to strict crude_numeric."""
    return crude_numeric(val, ctx)


def apply_polarity(val, polarity_name, direction="ingress", ctx=None, field=None):
    """Strict bidirectional polarity vocabulary conversion (Gate 2)."""
    conv = f"polarity:{polarity_name}"
    if polarity_name not in POLARITY_VOCABULARIES:
        _reject(conv, direction, val, f"polarity in {sorted(POLARITY_VOCABULARIES.keys())}", ctx)
    pair = POLARITY_VOCABULARIES[polarity_name]
    if direction == "ingress":
        if not isinstance(val, bool):
            _reject(conv, direction, val, "bool (True or False)", ctx)
        out = pair[val]
        _record_value_map(ctx, conv, direction, field, val, out=out)
        return out
    if not isinstance(val, str):
        _reject(conv, direction, val, f"str in {list(pair.values())}", ctx)
    low = val.strip().lower()
    if low == pair[True].lower():
        _record_value_map(ctx, conv, direction, field, val, out=True)
        return True
    if low == pair[False].lower():
        _record_value_map(ctx, conv, direction, field, val, out=False)
        return False
    _reject(conv, direction, val, f"str in {list(pair.values())}", ctx)


def render_ssh_boolean_command(source, value, tokens, field=None, ctx=None, apply_tokens_fn=None):
    """Render an SSH boolean write command using declarative negate or polarity form.

    Raises ConversionError on non-boolean input or missing False form.
    """
    trace = (ctx or {}).get("_trace")
    cmd_template = source.get("command", "") if isinstance(source, dict) else ""
    negate = source.get("negate") if isinstance(source, dict) else None
    polarity = source.get("polarity") if isinstance(source, dict) else None

    if not isinstance(value, bool):
        err = ConversionError("ssh_boolean", "ingress", value, "bool (True or False)", field=field)
        if trace is not None:
            trace.append({"gate": 3, "check": "ssh_render", "field": field,
                          "value": repr(value)[:100], "result": "fail", "error": str(err)})
        raise err

    if not negate and not polarity:
        err = ConversionError("ssh_boolean", "ingress", value,
                              "declared False form (negate or polarity)", field=field,
                              reason="SSH boolean write has no declared False form")
        if trace is not None:
            trace.append({"gate": 3, "check": "ssh_render", "field": field,
                          "value": value, "result": "fail", "error": str(err)})
        raise err

    render_tokens = dict(tokens or {})
    if polarity:
        word = apply_polarity(value, polarity, direction="ingress", ctx=ctx, field=field)
        render_tokens["value"] = word
        if field:
            render_tokens[field] = word
        cmd = apply_tokens_fn(cmd_template, render_tokens) if (apply_tokens_fn and "{" in cmd_template) else cmd_template
        form = f"polarity:{polarity}"
    else:
        if negate == "reverse":
            invert = "no " if value else ""
        elif negate is True:
            invert = "" if value else "no "
        else:
            err = ConversionError("ssh_boolean", "ingress", negate,
                                  "negate in {True, 'reverse'}", field=field)
            if trace is not None:
                trace.append({"gate": 3, "check": "ssh_render", "field": field,
                              "value": value, "result": "fail", "error": str(err)})
            raise err
        render_tokens["invert"] = invert
        cmd = apply_tokens_fn(cmd_template, render_tokens) if (apply_tokens_fn and "{" in cmd_template) else cmd_template
        if "{invert}" not in cmd_template:
            cmd = f"{invert}{cmd}"
        form = f"negate:{negate}"

    if trace is not None:
        trace.append({"gate": 3, "check": "ssh_render", "field": field,
                      "value": value, "form": form, "command": cmd, "result": "pass"})
    return cmd
