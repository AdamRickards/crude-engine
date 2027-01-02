"""G2 support for generator rule mib_index_enum_label_index_map (#467)."""

import os
import shutil

import pytest

from crude_engine.engine.crude import ConversionError
from crude_engine.engine.interpreter import FeatureEngine

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIRE = os.path.join(REPO, "crude_engine", "wire")

MIB_MAP = {
    "1": "link-flap",
    "2": "crc-error",
    "3": "duplex-mismatch",
    "4": "dhcp-snooping",
    "5": "arp-rate",
    "6": "bpdu-rate",
    "7": "mac-based-port-security",
    "8": "overload-detection",
    "9": "speed-duplex",
    "10": "loop-protection",
}
REASON_OID = "1.3.6.1.4.1.248.11.10.1.9.2.1.2"


class SNMPTransport:
    def __init__(self):
        self.calls = []

    def _walk_sync(self, oid):
        self.calls.append(str(oid))
        return {str(i): "1" for i in range(1, 11)}

    def _get_scalar_sync(self, oid):
        self.calls.append(str(oid))
        return "1"

    def _get_scalars_sync(self, *oids):
        self.calls.extend(str(o) for o in oids)
        return {str(o): "1" for o in oids}

    def _walk_columns_sync(self, oid_map):
        return {}


class MOPSClient:
    def __init__(self):
        self.queries = []

    def get_multi(self, queries, decode_strings=False):
        self.queries.extend(queries)
        out = {}
        for mib, table, fields in queries:
            rows = []
            for i in range(1, 11):
                row = {f: ("1" if i == 5 else "2") for f in fields}
                row["hm2AutoDisableReasons"] = str(i)
                rows.append(row)
            out.setdefault(mib, {})[table] = rows
        return out


class MOPSTransport:
    def __init__(self):
        self.client = MOPSClient()


def _engine(tmp_path, map_name):
    import yaml
    wire_dir = tmp_path / "wire"
    shutil.copytree(WIRE, wire_dir)
    path = wire_dir / "devmgmt.yaml"
    doc = yaml.safe_load(path.read_text())
    maps = doc.setdefault("value_maps", {})
    maps.pop("autodisable_reason_id", None)
    maps[map_name] = dict(MIB_MAP)
    attr = doc["attributes"]["hm2autodisablereasonoperation"]
    for proto in ("snmp", "mops"):
        attr["sources"][proto]["index_map"] = map_name
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    return FeatureEngine(wire_dir=str(wire_dir))


def test_snmp_arp_rate_uses_hm2autodisablereasons_mib(tmp_path):
    """SNMP resolves the arp-rate index_filter through hm2autodisablereasons_mib to reason index 5."""
    engine = _engine(tmp_path, "hm2autodisablereasons_mib")
    transport = SNMPTransport()
    out = engine.execute("get_arp_inspection", "snmp", transport)
    assert out["auto_disable"] is True
    assert any(call.endswith(REASON_OID + ".5") for call in transport.calls)


def test_snmp_port_security_uses_hm2autodisablereasons_mib(tmp_path):
    """SNMP resolves the mac-based-port-security index_filter through hm2autodisablereasons_mib to reason index 7."""
    engine = _engine(tmp_path, "hm2autodisablereasons_mib")
    transport = SNMPTransport()
    out = engine.execute("get_port_security", "snmp", transport)
    assert out["auto_disable_enabled"] is True
    assert any(call.endswith(REASON_OID + ".7") for call in transport.calls)


def test_mops_arp_rate_uses_hm2autodisablereasons_mib(tmp_path):
    """MOPS resolves the arp-rate index_filter through hm2autodisablereasons_mib and returns the reason operation."""
    engine = _engine(tmp_path, "hm2autodisablereasons_mib")
    transport = MOPSTransport()
    out = engine.execute("get_arp_inspection", "mops", transport)
    assert out["auto_disable"] is True
    assert any(q[1] == "hm2AutoDisableReasonEntry" for q in transport.client.queries)


def test_snmp_does_not_need_live_alias_autodisable_reason_id(tmp_path):
    """The live alias autodisable_reason_id is absent, and the MIB-named map still selects reason index 5."""
    engine = _engine(tmp_path, "hm2autodisablereasons_mib")
    wire = engine.load_wire("devmgmt", "snmp")
    assert "autodisable_reason_id" not in (wire.get("value_maps") or {})
    transport = SNMPTransport()
    engine.execute("get_arp_inspection", "snmp", transport)
    assert any(call.endswith(REASON_OID + ".5") for call in transport.calls)


def test_missing_hm2autodisablereasons_mib_raises(tmp_path):
    """Ifn't: an index_map naming hm2autodisablereasons_mib raises ConversionError when that map is absent."""
    import yaml
    _engine(tmp_path, "hm2autodisablereasons_mib")
    path = tmp_path / "wire" / "devmgmt.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["value_maps"].pop("hm2autodisablereasons_mib")
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    engine = FeatureEngine(wire_dir=str(tmp_path / "wire"))
    with pytest.raises(ConversionError, match="hm2autodisablereasons_mib"):
        engine.execute("get_arp_inspection", "snmp", SNMPTransport())


def test_unknown_autodisable_label_raises(tmp_path):
    """Ifn't: an index_filter that is not a hm2autodisablereasons_mib label raises ConversionError listing the labels."""
    engine = _engine(tmp_path, "hm2autodisablereasons_mib")
    schemas = tmp_path / "schemas"
    shutil.copytree(os.path.join(REPO, "crude_engine", "schemas"), schemas)
    arp = schemas / "arp.yaml"
    arp.write_text(arp.read_text().replace("index_filter: arp-rate", "index_filter: not-a-reason"))
    engine = FeatureEngine(wire_dir=str(tmp_path / "wire"), schemas_dir=str(schemas))
    with pytest.raises(ConversionError, match="arp-rate"):
        engine.execute("get_arp_inspection", "snmp", SNMPTransport())
