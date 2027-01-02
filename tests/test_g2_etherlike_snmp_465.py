"""G2 support for generator rule extra_mib_source_input (#465)."""

import os
import shutil

import pytest
import yaml

from crude_engine.engine.crude import ConversionError
from crude_engine.engine.interpreter import FeatureEngine

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIRE = os.path.join(REPO, "crude_engine", "wire")

LATE_READ = {
    "syntax": "Counter32",
    "type": "integer",
    "access": "r",
    "sources": {"snmp": {"read": {"oid": "1.3.6.1.2.1.10.7.2.1.8", "method": "walk"}}},
}
LATE_BUDGET = {
    "syntax": "Counter32",
    "type": "integer",
    "access": "r",
    "sources": {"snmp": {"write": {"oid": "1.3.6.1.2.1.10.7.2.1.8"}}},
}
INDEX_READ = {
    "syntax": "InterfaceIndex",
    "type": "integer",
    "access": "r",
    "sources": {"snmp": {"read": {"oid": "1.3.6.1.2.1.10.7.2.1.1", "method": "walk"}}},
}


class Transport:
    def __init__(self):
        self.walks = []

    def _walk_sync(self, oid):
        oid = str(oid)
        self.walks.append(oid)
        if oid == "1.3.6.1.2.1.2.2.1.2":
            return {"1": "port-a", "2": "port-b"}
        return {"1": "11", "2": "22"}

    def _get_scalar_sync(self, oid):
        return None

    def _get_scalars_sync(self, *oids):
        return {}

    def _walk_columns_sync(self, oid_map):
        return {}


def _engine(tmp_path, late, extra=None):
    wire_dir = tmp_path / "wire"
    shutil.copytree(WIRE, wire_dir)
    doc = {
        "version": "2.9.0",
        "feature": "etherlike",
        "meta": {"mib_sources": [{"mib": "EtherLike-MIB", "rfc": 3635}]},
        "attributes": {"dot3statslatecollisions": late},
    }
    if extra:
        doc["attributes"].update(extra)
    (wire_dir / "etherlike.yaml").write_text(yaml.safe_dump(doc, sort_keys=False))
    return FeatureEngine(wire_dir=str(wire_dir))


def _stats(engine):
    transport = Transport()
    out = engine.execute("get_interface_statistics", "snmp", transport)
    ether_walks = [w for w in transport.walks if w.startswith("1.3.6.1.2.1.10.7")]
    return out, ether_walks


def test_etherlike_snmp_only_late_collisions_are_read(tmp_path):
    """An SNMP-only EtherLike late-collision column with no MOPS binding is read into late_collisions."""
    out, walks = _stats(_engine(tmp_path, LATE_READ))
    assert [row["late_collisions"] for row in out.values()] == [11, 22]
    assert walks == ["1.3.6.1.2.1.10.7.2.1.8"]


def test_etherlike_call_budget_write_only_is_not_walked(tmp_path):
    """A call-budget EtherLike column that keeps only sources.snmp.write is not walked, and late_collisions stays the default."""
    out, walks = _stats(_engine(tmp_path, LATE_BUDGET, {"dot3statsindex": INDEX_READ}))
    assert [row["late_collisions"] for row in out.values()] == [0, 0]
    assert "1.3.6.1.2.1.10.7.2.1.8" not in walks


def test_etherlike_other_snmp_only_column_is_readable(tmp_path):
    """An SNMP-only EtherLike column other than late collisions is gathered without a MOPS binding."""
    from crude_engine.drivers.snmp_driver import SNMPDriver

    class Walk:
        def _walk_sync(self, oid):
            return {"1": "4"}

        def _get_scalars_sync(self, *oids):
            return {}

    drv = SNMPDriver(Walk(), attr_types={"dot3statsindex": "integer"}, attr_syntaxes={"dot3statsindex": "InterfaceIndex"})
    out = drv.gather([("dot3statsindex", dict(INDEX_READ["sources"]["snmp"]["read"]))], {})
    assert out["dot3statsindex"] == {"1": "4"}


def test_etherlike_non_numeric_counter_raises():
    """Ifn't: a non-numeric EtherLike late-collision value raises ConversionError naming the OID."""
    from crude_engine.drivers.snmp_driver import SNMPDriver

    class Walk:
        def _walk_sync(self, oid):
            return {"1": "nope"}

        def _get_scalars_sync(self, *oids):
            return {}

    drv = SNMPDriver(
        Walk(),
        attr_types={"dot3statslatecollisions": "integer"},
        attr_syntaxes={"dot3statslatecollisions": "Counter32"},
    )
    with pytest.raises(ConversionError, match="1.3.6.1.2.1.10.7.2.1.8"):
        drv.gather([("dot3statslatecollisions", dict(LATE_READ["sources"]["snmp"]["read"]))], {})
