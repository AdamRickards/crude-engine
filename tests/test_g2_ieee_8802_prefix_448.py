"""G2 support for generator rule ieee_8802_oid_prefix_1_0_8802 (#448)."""

import pytest

from crude_engine.drivers.snmp_driver import SNMPDriver
from crude_engine.engine.crude import ConversionError


class Transport:
    def __init__(self, gets):
        self.gets = gets
        self.requested = []

    def _walk_sync(self, oid):
        self.requested.append(oid)
        return {}

    def _get_scalars_sync(self, *oids):
        self.requested.extend(oids)
        return {o: self.gets.get(o) for o in oids}


def test_canonical_ieee_8802_scalar_oid_is_read():
    """An SNMP get declared at canonical 1.0.8802 reads the value stored at that OID."""
    transport = Transport({"1.0.8802.1.1.2.1.3.2.0": "5"})
    drv = SNMPDriver(transport, attr_types={"lldplocchassisidsubtype": "integer"}, attr_syntaxes={"lldplocchassisidsubtype": "Integer32"})
    out = drv.gather([("lldplocchassisidsubtype", {"oid": "1.0.8802.1.1.2.1.3.2", "method": "get"})], {})
    assert out["lldplocchassisidsubtype"] == 5
    assert "1.0.8802.1.1.2.1.3.2.0" in transport.requested


def test_canonical_ieee_8802_scalar_rejects_non_integer():
    """Ifn't: a canonical 1.0.8802 integer scalar whose wire value is not an integer raises ConversionError."""
    transport = Transport({"1.0.8802.1.1.2.1.3.2.0": "nope"})
    drv = SNMPDriver(transport, attr_types={"lldplocchassisidsubtype": "integer"}, attr_syntaxes={"lldplocchassisidsubtype": "Integer32"})
    with pytest.raises(ConversionError):
        drv.gather([("lldplocchassisidsubtype", {"oid": "1.0.8802.1.1.2.1.3.2", "method": "get"})], {})
