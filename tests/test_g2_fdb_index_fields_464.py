"""G2 support for generator rule fdb_index_fields (#464)."""

import pytest

from crude_engine.drivers.snmp_driver import SNMPDriver
from crude_engine.engine.crude import ConversionError

FDB_INDEX = [
    {"name": "dot1qFdbId", "type": "integer"},
    {"name": "dot1qTpFdbAddress", "type": "fixed_string", "size": 6},
]

PORT_SOURCE = {
    "oid": "1.3.6.1.2.1.17.7.1.2.2.1.2",
    "method": "walk",
    "index_fields": FDB_INDEX,
    "key_field": "dot1qTpFdbAddress",
}

STATUS_SOURCE = {
    "oid": "1.3.6.1.2.1.17.7.1.2.2.1.3",
    "method": "walk",
    "index_fields": FDB_INDEX,
    "key_field": "dot1qTpFdbAddress",
}


class Transport:
    def __init__(self, walks):
        self.walks = walks

    def _walk_sync(self, oid):
        return dict(self.walks.get(oid, {}))

    def _get_scalars_sync(self, *oids):
        return {}


def _gather(attr, source, walk):
    drv = SNMPDriver(
        Transport({source["oid"]: walk}),
        attr_types={attr: "integer"},
        attr_syntaxes={attr: "INTEGER"},
    )
    return drv.gather([(attr, dict(source))], {})


def test_fdb_port_key_field_decomposes_without_value_from_index():
    """dot1qTpFdbPort with key_field and no value_from_index is keyed by the MAC index and keeps the walked port."""
    out = _gather("dot1qtpfdbport", PORT_SOURCE, {"1.100.96.56.63.74.161": "5"})
    assert out["dot1qtpfdbport"] == {"100.96.56.63.74.161": 5}


def test_fdb_status_key_field_keeps_walked_status():
    """dot1qTpFdbStatus with key_field and no value_from_index keeps the walked status as the value."""
    out = _gather("dot1qtpfdbstatus", STATUS_SOURCE, {"1.100.96.56.63.74.161": "3"})
    assert out["dot1qtpfdbstatus"] == {"100.96.56.63.74.161": 3}


def test_fdb_port_rejects_short_mac_suffix():
    """Ifn't: a dot1qTpFdbPort suffix shorter than the fixed 6-octet MAC raises ConversionError naming the OID and INDEX."""
    with pytest.raises(ConversionError, match="1.3.6.1.2.1.17.7.1.2.2.1.2.*INDEX"):
        _gather("dot1qtpfdbport", PORT_SOURCE, {"1.7.100": "6"})


def test_fdb_status_rejects_short_mac_suffix():
    """Ifn't: a dot1qTpFdbStatus suffix shorter than the fixed 6-octet MAC raises ConversionError naming the OID and INDEX."""
    with pytest.raises(ConversionError, match="1.3.6.1.2.1.17.7.1.2.2.1.3.*INDEX"):
        _gather("dot1qtpfdbstatus", STATUS_SOURCE, {"1.7.100": "6"})
