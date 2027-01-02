"""G2 support for generator rule not_accessible_index_walk_sibling_oid (#452)."""

import pytest

from crude_engine.drivers.snmp_driver import SNMPDriver
from crude_engine.engine.crude import ConversionError


class Transport:
    def __init__(self, walks):
        self.walks = walks

    def _walk_sync(self, oid):
        return dict(self.walks.get(oid, {}))

    def _get_scalars_sync(self, *oids):
        return {}


def _gather(attr, source, walk, syntax, schema_type):
    drv = SNMPDriver(
        Transport({source["oid"]: walk}),
        attr_types={attr: schema_type},
        attr_syntaxes={attr: syntax},
    )
    return drv.gather([(attr, source)], {})


OUI_SOURCE = {
    "oid": "1.0.8802.1.1.2.1.4.4.1.4",
    "method": "walk",
    "index_fields": [
        {"name": "lldpRemTimeMark", "type": "integer"},
        {"name": "lldpRemLocalPortNum", "type": "integer"},
        {"name": "lldpRemIndex", "type": "integer"},
        {"name": "lldpRemOrgDefInfoOUI", "type": "fixed_string", "size": 3},
        {"name": "lldpRemOrgDefInfoSubtype", "type": "integer"},
        {"name": "lldpRemOrgDefInfoIndex", "type": "integer"},
    ],
    "value_from_index": "lldpRemOrgDefInfoOUI",
}

MAC_SOURCE = {
    "oid": "1.3.6.1.2.1.17.7.1.3.1.1.1",
    "method": "walk",
    "index_fields": [
        {"name": "dot1qFdbId", "type": "integer"},
        {"name": "dot1qStaticUnicastAddress", "type": "fixed_string", "size": 6},
        {"name": "dot1qStaticUnicastReceivePort", "type": "integer"},
    ],
    "value_from_index": "dot1qStaticUnicastAddress",
}

OID_SOURCE = {
    "oid": "1.3.6.1.2.1.4.24.7.1.7",
    "method": "walk",
    "index_fields": [
        {"name": "inetCidrRouteDestType", "type": "integer"},
        {"name": "inetCidrRoutePolicy", "type": "octet_string"},
    ],
    "value_from_index": "inetCidrRoutePolicy",
}

INT_SOURCE = {
    "oid": "1.3.6.1.4.1.248.11.10.1.3.1.10.1.4",
    "method": "walk",
    "index_fields": [
        {"name": "hm2DevMgmtSwFileLocation", "type": "integer"},
        {"name": "hm2DevMgmtSwFileType", "type": "integer"},
        {"name": "hm2DevMgmtSwFileIdx", "type": "integer"},
    ],
    "value_from_index": "hm2DevMgmtSwFileIdx",
}


def test_octet_index_value_is_colon_hex():
    """A not-accessible 3-octet index extracted from a sibling walk is returned as colon hex."""
    out = _gather(
        "lldpremorgdefinfooui",
        OUI_SOURCE,
        {"0.1.1.0.128.194.1.1": "7"},
        "OCTET STRING",
        "string",
    )
    assert out["lldpremorgdefinfooui"] == {"0.1.1.0.128.194.1.1": "00:80:c2"}


def test_octet_index_value_rejects_short_mac():
    """Ifn't: an extracted octet index shorter than a MAC raises ConversionError."""
    source = dict(MAC_SOURCE)
    source["index_fields"] = [
        {"name": "dot1qFdbId", "type": "integer"},
        {"name": "dot1qStaticUnicastAddress", "type": "octet_string"},
        {"name": "dot1qStaticUnicastReceivePort", "type": "integer"},
    ]
    with pytest.raises(ConversionError, match="crude_octet"):
        _gather(
            "dot1qstaticunicastaddress",
            source,
            {"1.2.10.11.5": "7"},
            "MacAddress",
            "string",
        )


def test_mac_index_value_is_colon_mac():
    """A not-accessible MAC index extracted from a sibling walk is returned as a colon MAC."""
    out = _gather(
        "dot1qstaticunicastaddress",
        MAC_SOURCE,
        {"1.100.96.56.63.74.161.5": "7"},
        "MacAddress",
        "string",
    )
    assert out["dot1qstaticunicastaddress"] == {"1.100.96.56.63.74.161.5": "64:60:38:3f:4a:a1"}


def test_object_identifier_index_value_is_dotted_oid():
    """A not-accessible OBJECT IDENTIFIER index extracted from a sibling walk is returned dotted."""
    out = _gather(
        "inetcidrroutepolicy",
        OID_SOURCE,
        {"1.2.1.3": "7"},
        "OBJECT IDENTIFIER",
        "string",
    )
    assert out["inetcidrroutepolicy"] == {"1.2.1.3": "1.3"}


def test_object_identifier_index_value_rejects_one_arc():
    """Ifn't: an extracted OBJECT IDENTIFIER index with one arc raises ConversionError."""
    with pytest.raises(ConversionError, match="crude_oid"):
        _gather(
            "inetcidrroutepolicy",
            OID_SOURCE,
            {"1.1.7": "7"},
            "OBJECT IDENTIFIER",
            "string",
        )


def test_integer_index_value_stays_integer():
    """A not-accessible integer index extracted from a sibling walk stays the integer value."""
    out = _gather(
        "hm2devmgmtswfileidx",
        INT_SOURCE,
        {"1.2.3": "9"},
        "Integer32",
        "integer",
    )
    assert out["hm2devmgmtswfileidx"] == {"1.2.3": 3}


def test_integer_index_value_rejects_non_numeric_suffix():
    """Ifn't: a sibling suffix that is not numeric raises ConversionError naming the OID and INDEX shape."""
    with pytest.raises(ConversionError, match="rfc_index") as exc:
        _gather(
            "hm2devmgmtswfileidx",
            INT_SOURCE,
            {"1.2.x": "9"},
            "Integer32",
            "integer",
        )
    assert INT_SOURCE["oid"] in str(exc.value)
    assert "INDEX" in str(exc.value)
