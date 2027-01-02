"""G2 support for generator rule binary_octet_index_crude_octet (#447)."""

import copy

import pytest
import yaml

from crude_engine.drivers.mops_driver import MOPSDriver
from crude_engine.engine.crude import ConversionError

LLDP_ROWS = [{
    "lldpRemTimeMark": "0",
    "lldpRemLocalPortNum": "1",
    "lldpRemIndex": "1",
    "lldpRemOrgDefInfoOUI": "00 80 c2",
    "lldpRemOrgDefInfoSubtype": "1",
    "lldpRemOrgDefInfoIndex": "10",
    "lldpRemOrgDefInfo": "41 42",
}]

Q_ROWS = [{
    "ieee8021QBridgeProtocolGroupComponentId": "1",
    "ieee8021QBridgeProtocolTemplateFrameType": "2",
    "ieee8021QBridgeProtocolTemplateProtocolValue": "08 00",
    "ieee8021QBridgeProtocolGroupId": "5",
}]


class Client:
    def __init__(self, data):
        self.data = data
        self.requested = []

    def get_multi(self, queries, decode_strings=False):
        out = {}
        for mib, table, fields in queries:
            self.requested.append((mib, table, list(fields)))
            out.setdefault(mib, {})[table] = [dict(r) for r in self.data.get((mib, table), [])]
        return out


class Transport:
    def __init__(self, data):
        self.client = Client(data)


def _source(path, attr):
    doc = yaml.safe_load(open(path))
    attr_def = doc["attributes"][attr]
    src = dict(attr_def["sources"]["mops"]["read"])
    return attr_def, src, doc.get("value_maps") or {}


def _gather(path, attr, rows, source_update=None):
    attr_def, src, maps = _source(path, attr)
    if source_update:
        src.update(source_update)
    data = {(src["mib"], src["table"]): rows}
    transport = Transport(data)
    drv = MOPSDriver(
        transport,
        attr_types={attr: attr_def.get("type")},
        attr_syntaxes={attr: attr_def.get("syntax")},
    )
    out = drv.gather([(attr, src)], maps)
    return out, transport.client.requested


def test_lldp_org_def_compound_key_keeps_oui_as_colon_hex():
    """A MOPS LLDP org-def row keyed by integer index 10 is returned under 0.1.1.00:80:c2.1.10."""
    out, _ = _gather(
        "crude_engine/wire/lldp.yaml",
        "lldpremorgdefinfo",
        copy.deepcopy(LLDP_ROWS),
        {
            "key_tag": "crude_octet",
            "index_fields": [
                "lldpRemTimeMark",
                "lldpRemLocalPortNum",
                "lldpRemIndex",
                "lldpRemOrgDefInfoOUI",
                "lldpRemOrgDefInfoSubtype",
                "lldpRemOrgDefInfoIndex",
            ],
        },
    )
    assert list(out["lldpremorgdefinfo"]) == ["0.1.1.00:80:c2.1.10"]


def test_lldp_org_def_compound_key_rejects_missing_index_column():
    """Ifn't: a compound binary index missing its OUI column raises ConversionError."""
    row = copy.deepcopy(LLDP_ROWS[0])
    del row["lldpRemOrgDefInfoOUI"]
    with pytest.raises(ConversionError, match="compound binary index column missing"):
        _gather(
            "crude_engine/wire/lldp.yaml",
            "lldpremorgdefinfo",
            [row],
            {
                "key_tag": "crude_octet",
                "index_fields": [
                    "lldpRemTimeMark",
                    "lldpRemLocalPortNum",
                    "lldpRemIndex",
                    "lldpRemOrgDefInfoOUI",
                    "lldpRemOrgDefInfoSubtype",
                    "lldpRemOrgDefInfoIndex",
                ],
            },
        )


def test_qbridge_protocol_value_key_is_colon_hex():
    """A MOPS protocol-group row whose index field is the binary protocol value is keyed 08:00."""
    out, _ = _gather(
        "crude_engine/wire/ieee8021-q-bridge.yaml",
        "ieee8021qbridgeprotocolgroupid",
        copy.deepcopy(Q_ROWS),
        {"key_tag": "crude_octet"},
    )
    assert list(out["ieee8021qbridgeprotocolgroupid"]) == ["08:00"]


def test_qbridge_protocol_value_key_rejects_non_hex():
    """Ifn't: a binary protocol-value key that is not hex bytes raises ConversionError."""
    row = copy.deepcopy(Q_ROWS[0])
    row["ieee8021QBridgeProtocolTemplateProtocolValue"] = "zz zz"
    with pytest.raises(ConversionError, match="crude_octet"):
        _gather(
            "crude_engine/wire/ieee8021-q-bridge.yaml",
            "ieee8021qbridgeprotocolgroupid",
            [row],
            {"key_tag": "crude_octet"},
        )


def test_compound_index_columns_are_requested():
    """Gather requests every declared INDEX column when key_tag is crude_octet."""
    _, requested = _gather(
        "crude_engine/wire/lldp.yaml",
        "lldpremorgdefinfo",
        copy.deepcopy(LLDP_ROWS),
        {
            "key_tag": "crude_octet",
            "index_fields": [
                "lldpRemTimeMark",
                "lldpRemLocalPortNum",
                "lldpRemIndex",
                "lldpRemOrgDefInfoOUI",
                "lldpRemOrgDefInfoSubtype",
                "lldpRemOrgDefInfoIndex",
            ],
        },
    )
    fields = set()
    for _, _, names in requested:
        fields.update(names)
    assert "lldpRemOrgDefInfoOUI" in fields
