"""G2 support for generator rules mib_enum_label_value_map and two_value_enum_to_bool_positive_true (#449)."""

import pytest

from crude_engine.drivers.mops_driver import MOPSDriver
from crude_engine.drivers.snmp_driver import SNMPDriver
from crude_engine.engine import crude
from crude_engine.engine.crude import ConversionError


LABELS = {"1": "unknown", "2": "transparent-only", "3": "sourceroute-only", "4": "srt"}
BOOLS = {"1": True, "2": False}


class SnmpTransport:
    def __init__(self, value):
        self.value = value

    def _walk_sync(self, oid):
        return {}

    def _get_scalars_sync(self, *oids):
        return {o: self.value for o in oids}


class MopsClient:
    def __init__(self, value):
        self.value = value

    def get_multi(self, queries, decode_strings=False):
        out = {}
        for mib, table, fields in queries:
            out.setdefault(mib, {})[table] = [{"dot1dBaseType": self.value}]
        return out


class MopsTransport:
    def __init__(self, value):
        self.client = MopsClient(value)


def _snmp_label(value):
    drv = SNMPDriver(
        SnmpTransport(value),
        attr_types={"dot1dbasetype": "integer"},
        attr_syntaxes={"dot1dbasetype": "INTEGER"},
    )
    source = {"oid": "1.3.6.1.2.1.17.1.3", "method": "get", "value_map": "dot1dbasetype_mib"}
    return drv.gather([("dot1dbasetype", source)], {"dot1dbasetype_mib": LABELS})


def _mops_label(value):
    drv = MOPSDriver(
        MopsTransport(value),
        attr_types={"dot1dbasetype": "integer"},
        attr_syntaxes={"dot1dbasetype": "INTEGER"},
    )
    source = {
        "mib": "BRIDGE-MIB",
        "table": "dot1dBase",
        "field": "dot1dBaseType",
        "value_map": "dot1dbasetype_mib",
    }
    return drv.gather([("dot1dbasetype", source)], {"dot1dbasetype_mib": LABELS})


def test_snmp_mib_enum_read_returns_label():
    """An SNMP read bound to an emitted MIB label map returns the MIB label for wire value 2."""
    assert _snmp_label("2")["dot1dbasetype"] == "transparent-only"


def test_snmp_mib_enum_read_rejects_unknown_wire_value():
    """Ifn't: an SNMP read bound to an emitted MIB label map rejects wire value 9 and lists accepted keys."""
    with pytest.raises(ConversionError, match="expected wire key in"):
        _snmp_label("9")


def test_mops_mib_enum_read_returns_label():
    """A MOPS read bound to an emitted MIB label map returns the MIB label for wire value 2."""
    assert _mops_label("2")["dot1dbasetype"] == "transparent-only"


def test_mops_mib_enum_read_rejects_unknown_wire_value():
    """Ifn't: a MOPS read bound to an emitted MIB label map rejects wire value 9 and lists accepted keys."""
    with pytest.raises(ConversionError, match="expected wire key in"):
        _mops_label("9")


def test_mib_label_write_encodes_wire_key():
    """Ingress of MIB label transparent-only encodes wire key 2."""
    assert crude.apply_value_map("transparent-only", LABELS, direction="ingress", map_name="dot1dbasetype_mib", strict=True) == "2"


def test_mib_label_write_rejects_numeric_default():
    """Ifn't: ingress of numeric 1 against a MIB label map raises and lists accepted labels."""
    with pytest.raises(ConversionError, match="expected value in"):
        crude.apply_value_map(1, LABELS, direction="ingress", map_name="dot1dbasetype_mib", strict=True)


def test_two_value_bool_write_encodes_positive_true():
    """Ingress of True against a two-value bool map encodes the positive wire key 1."""
    assert crude.apply_value_map(True, BOOLS, direction="ingress", map_name="bool_mib", strict=True) == "1"


def test_two_value_bool_write_rejects_label():
    """Ifn't: ingress of label enable against a bool map raises and lists True and False."""
    with pytest.raises(ConversionError, match="expected value in"):
        crude.apply_value_map("enable", BOOLS, direction="ingress", map_name="bool_mib", strict=True)
