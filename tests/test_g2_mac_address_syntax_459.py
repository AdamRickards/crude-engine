"""G2 support for generator rule mac_address_syntax_format (#459)."""

import copy

import pytest
import yaml

from crude_engine.drivers.mops_driver import MOPSDriver
from crude_engine.drivers.snmp_driver import SNMPDriver
from crude_engine.engine.crude import ConversionError
from crude_engine.engine.interpreter import WireContext


class SnmpTransport:
    def __init__(self, walks=None, gets=None):
        self.walks = walks or {}
        self.gets = gets or {}

    def _walk_sync(self, oid):
        return dict(self.walks.get(oid, {}))

    def _get_scalars_sync(self, *oids):
        return {o: self.gets.get(o) for o in oids}


class MopsClient:
    def __init__(self, response):
        self.response = response

    def get_multi(self, queries, decode_strings=False):
        return copy.deepcopy(self.response)


class MopsTransport:
    def __init__(self, response):
        self.client = MopsClient(response)


def _snmp(attr, source, syntax, schema_type, walks=None, gets=None):
    drv = SNMPDriver(
        SnmpTransport(walks, gets),
        attr_types={attr: schema_type},
        attr_syntaxes={attr: syntax},
    )
    return drv.gather([(attr, source)], {})


def test_scalar_mac_value_is_colon_mac():
    """A directly read MacAddress scalar is returned as a colon-separated MAC."""
    out = _snmp(
        "dot1dbasebridgeaddress",
        {"oid": "1.3.6.1.2.1.17.1.1", "method": "get", "value_format": "mac"},
        "MacAddress",
        "string",
        gets={"1.3.6.1.2.1.17.1.1.0": "64 60 38 3f 4a a1"},
    )
    assert out["dot1dbasebridgeaddress"] == "64:60:38:3f:4a:a1"


def test_scalar_mac_value_rejects_short_octets():
    """Ifn't: a directly read MacAddress scalar shorter than six octets raises ConversionError."""
    with pytest.raises(ConversionError, match="crude_octet"):
        _snmp(
            "dot1dbasebridgeaddress",
            {"oid": "1.3.6.1.2.1.17.1.1", "method": "get", "value_format": "mac"},
            "MacAddress",
            "string",
            gets={"1.3.6.1.2.1.17.1.1.0": "64 60 38 3f 4a"},
        )


def test_plain_walk_mac_key_is_colon_mac():
    """A plain SNMP walk with key_format mac returns the six-octet suffix as a colon MAC."""
    out = _snmp(
        "dot1dtpfdbport",
        {"oid": "1.3.6.1.2.1.17.4.3.1.2", "method": "walk", "key_format": "mac"},
        "Integer32",
        "integer",
        walks={"1.3.6.1.2.1.17.4.3.1.2": {"100.96.56.63.74.161": "5"}},
    )
    assert out["dot1dtpfdbport"] == {"64:60:38:3f:4a:a1": 5}


def test_plain_walk_mac_key_rejects_wrong_length():
    """Ifn't: a plain walk suffix that is not six decimal octets raises ConversionError."""
    with pytest.raises(ConversionError, match="key_format mac"):
        _snmp(
            "dot1dtpfdbport",
            {"oid": "1.3.6.1.2.1.17.4.3.1.2", "method": "walk", "key_format": "mac"},
            "Integer32",
            "integer",
            walks={"1.3.6.1.2.1.17.4.3.1.2": {"100.96.56.63.74": "5"}},
        )


def test_compound_walk_formats_mac_component_when_key_field_absent():
    """A compound sibling walk with key_format mac and no key_field formats the MAC component."""
    source = {
        "oid": "1.2.3",
        "method": "walk",
        "index_fields": [
            {"name": "comp", "type": "integer"},
            {"name": "vlan", "type": "integer"},
            {"name": "mac", "type": "fixed_string", "size": 6},
        ],
        "value_from_index": "mac",
        "key_format": "mac",
        "value_format": "mac",
    }
    out = _snmp(
        "a",
        source,
        "MacAddress",
        "string",
        walks={"1.2.3": {"1.7.100.96.56.63.74.161": "1"}},
    )
    assert out["a"] == {"1.7.64:60:38:3f:4a:a1": "64:60:38:3f:4a:a1"}


def test_compound_walk_mac_component_rejects_short_suffix():
    """Ifn't: a compound suffix too short for its MAC component raises ConversionError naming the OID and INDEX shape."""
    source = {
        "oid": "1.2.3",
        "method": "walk",
        "index_fields": [
            {"name": "comp", "type": "integer"},
            {"name": "vlan", "type": "integer"},
            {"name": "mac", "type": "fixed_string", "size": 6},
        ],
        "value_from_index": "mac",
        "key_format": "mac",
        "value_format": "mac",
    }
    with pytest.raises(ConversionError, match="rfc_index") as exc:
        _snmp("a", source, "MacAddress", "string", walks={"1.2.3": {"1.7.100.96": "1"}})
    assert "1.2.3" in str(exc.value)
    assert "INDEX" in str(exc.value)


def _mops_fdb(address, attrs=("dot1dtpfdbaddress", "dot1dtpfdbport")):
    doc = yaml.safe_load(open("crude_engine/wire/bridge.yaml"))
    response = {"BRIDGE-MIB": {"dot1dTpFdbEntry": [{
        "dot1dTpFdbAddress": address,
        "dot1dTpFdbPort": "5",
        "dot1dTpFdbStatus": "3",
    }]}}
    ctxs = []
    for attr in attrs:
        a = doc["attributes"][attr]
        ctxs.append((attr, WireContext(
            wire_def=doc,
            wire_attr=a,
            proto_src=a["sources"]["mops"],
            value_maps=doc.get("value_maps") or {},
            access=a.get("access", "r"),
            wire_name=attr,
            wire_source="bridge",
            syntax=a.get("syntax", ""),
            schema_type=a.get("type", ""),
            validation={},
        )))
    drv = MOPSDriver(MopsTransport(response))
    return drv.gather_and_decode(ctxs, doc.get("value_maps") or {})


def test_mops_mac_index_key_is_colon_mac():
    """A MOPS table keyed by a MacAddress index returns that key as a colon MAC."""
    out = _mops_fdb("64 60 38 3f 4a a1")
    assert list(out["dot1dtpfdbport"]) == ["64:60:38:3f:4a:a1"]
    assert list(out["dot1dtpfdbaddress"]) == ["64:60:38:3f:4a:a1"]


def test_mops_mac_index_key_rejects_garbage():
    """Ifn't: a MOPS MacAddress index that is not six hex octets raises ConversionError."""
    with pytest.raises(ConversionError, match="crude_octet"):
        _mops_fdb("zz 60 38 3f 4a a1", attrs=("dot1dtpfdbport",))
