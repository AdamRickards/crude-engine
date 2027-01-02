"""G2 support for generator rule rowstatus_mib_enum (#463)."""

import pytest

from crude_engine.drivers.snmp_driver import SNMPDriver
from crude_engine.engine.crude import ConversionError
from crude_engine.engine.interpreter import WireContext

LABELS = {
    "1": "active",
    "2": "notInService",
    "3": "notReady",
    "4": "createAndGo",
    "5": "createAndWait",
    "6": "destroy",
}
MAP_NAME = "hm2mrprowstatus_mib"


class Walk:
    def __init__(self, rows):
        self.rows = rows
        self.sets = []

    def _walk_sync(self, oid):
        return dict(self.rows)

    def _get_scalars_sync(self, *oids):
        return {}

    def _set_oids_sync(self, *pairs):
        self.sets.extend(pairs)


def _read(rows):
    source = {
        "oid": "1.3.6.1.4.1.248.11.40.1.1.1.1.26",
        "method": "walk",
        "value_map": MAP_NAME,
    }
    drv = SNMPDriver(
        Walk(rows),
        attr_types={"hm2mrprowstatus": "integer"},
        attr_syntaxes={"hm2mrprowstatus": "RowStatus"},
    )
    return drv.gather([("hm2mrprowstatus", source)], {MAP_NAME: dict(LABELS)})


def _encode(value):
    attr = {
        "syntax": "RowStatus",
        "type": "integer",
        "access": "ru",
        "sources": {"snmp": {"value_map": MAP_NAME, "write": {"oid": "1.3.6.1.4.1.248.11.40.1.1.1.1.26", "value_map": MAP_NAME}}},
    }
    ctx = WireContext(
        wire_def={"value_maps": {MAP_NAME: dict(LABELS)}},
        wire_attr=attr,
        proto_src=attr["sources"]["snmp"],
        value_maps={MAP_NAME: dict(LABELS)},
        access="ru",
        wire_name="hm2mrprowstatus",
        wire_source="l2redundancy",
        syntax="RowStatus",
        schema_type="integer",
        validation={},
    )
    drv = SNMPDriver(None, attr_types={"hm2mrprowstatus": "integer"}, attr_syntaxes={"hm2mrprowstatus": "RowStatus"})
    return drv._crude_encode("hm2mrprowstatus", value, ctx, {MAP_NAME: dict(LABELS)})


def test_rowstatus_reads_translate_six_mib_labels():
    """RowStatus reads through the six MIB labels return active, notInService, notReady, createAndGo, createAndWait and destroy."""
    out = _read({"1": "1", "2": "2", "3": "3", "4": "4", "5": "5", "6": "6"})
    assert out["hm2mrprowstatus"] == {
        "1": "active",
        "2": "notInService",
        "3": "notReady",
        "4": "createAndGo",
        "5": "createAndWait",
        "6": "destroy",
    }


def test_rowstatus_writes_translate_labels_to_numbers():
    """RowStatus writes translate each of the six MIB labels back to its numeric value."""
    assert [_encode(label) for label in LABELS.values()] == ["1", "2", "3", "4", "5", "6"]


def test_rowstatus_read_rejects_unknown_value():
    """Ifn't: a RowStatus read value outside 1..6 raises ConversionError listing the accepted wire keys."""
    with pytest.raises(ConversionError, match="wire key"):
        _read({"1": "7"})


def test_rowstatus_write_rejects_unknown_label():
    """Ifn't: a RowStatus write label that is not one of the six MIB labels raises ConversionError listing the accepted labels."""
    with pytest.raises(ConversionError, match="createAndGo"):
        _encode("bogus")


def test_snmp_create_and_delete_keep_numeric_rowstatus():
    """SNMP createAndGo writes RowStatus 4 and delete writes destroy 6 without translating through the label map."""
    transport = Walk({})
    drv = SNMPDriver(transport, attr_types={}, attr_syntaxes={})
    drv.create_row({"oid": "1.3.6.1.4.1.248.11.40.1.1.1.1.26"}, "hm2mrprowstatus", "1", {}, {MAP_NAME: dict(LABELS)}, create_method="createAndGo")
    drv.delete_row({"oid": "1.3.6.1.4.1.248.11.40.1.1.1.1.26"}, "hm2mrprowstatus", "1")
    assert ( "1.3.6.1.4.1.248.11.40.1.1.1.1.26.1", 4) in transport.sets
    assert ("1.3.6.1.4.1.248.11.40.1.1.1.1.26.1", 6) in transport.sets
