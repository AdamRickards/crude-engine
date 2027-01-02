"""G2 support for generator rule p_bridge_augmented_entry_index_field (#462)."""

import pytest

from crude_engine.drivers.mops_driver import MOPSDriver
from crude_engine.engine.crude import ConversionError

HC_ROWS = [
    {"dot1dTpPort": "1", "dot1dTpHCPortInFrames": "10", "dot1dBasePort": "9"},
    {"dot1dTpPort": "2", "dot1dTpHCPortInFrames": "20", "dot1dBasePort": "8"},
]


class Client:
    def __init__(self, data):
        self.data = data
        self.queries = []

    def get_multi(self, queries, decode_strings=False):
        self.queries.extend(queries)
        out = {}
        for mib, table, fields in queries:
            out.setdefault(mib, {})[table] = [dict(r) for r in self.data.get((mib, table), [])]
        return out


class Transport:
    def __init__(self, data):
        self.client = Client(data)


def _gather(attr, source, syntax, data):
    transport = Transport(data)
    drv = MOPSDriver(transport, attr_types={attr: "string"}, attr_syntaxes={attr: syntax})
    out = drv.gather([(attr, dict(source))], {})
    return out, transport.client.queries


def test_tp_hc_port_leaf_groups_by_dot1d_tp_port():
    """dot1dTpHCPortInFrames is keyed by dot1dTpPort, not dot1dBasePort."""
    source = {
        "mib": "P-BRIDGE-MIB",
        "table": "dot1dTpHCPortEntry",
        "field": "dot1dTpHCPortInFrames",
        "index_field": "dot1dTpPort",
    }
    out, _ = _gather(
        "dot1dtphcportinframes", source, "Counter64",
        {("P-BRIDGE-MIB", "dot1dTpHCPortEntry"): HC_ROWS},
    )
    assert set(out["dot1dtphcportinframes"]) == {"1", "2"}


def test_tp_hc_port_entry_container_raises():
    """Ifn't: reading the not-accessible dot1dTpHCPortEntry container raises ConversionError naming it."""
    source = {
        "mib": "P-BRIDGE-MIB",
        "table": "dot1dTpHCPortTable",
        "field": "dot1dTpHCPortEntry",
        "index_field": "dot1dTpPort",
    }
    with pytest.raises(ConversionError, match="dot1dTpHCPortEntry"):
        _gather(
            "dot1dtphcportentry", source, "Dot1dTpHCPortEntry",
            {("P-BRIDGE-MIB", "dot1dTpHCPortTable"): HC_ROWS},
        )


def test_tp_port_overflow_table_container_raises():
    """Ifn't: reading the not-accessible dot1dTpPortOverflowTable container raises ConversionError naming it."""
    source = {
        "mib": "P-BRIDGE-MIB",
        "table": "dot1dTp",
        "field": "dot1dTpPortOverflowTable",
        "index_field": "dot1dTpPort",
    }
    with pytest.raises(ConversionError, match="dot1dTpPortOverflowTable"):
        _gather("dot1dtpportoverflowtable", source, "Dot1dTpPortOverflowEntry", {})


def test_container_read_is_not_sent_to_mops():
    """A conceptual Entry container is rejected before any MOPS get_multi."""
    source = {
        "mib": "P-BRIDGE-MIB",
        "table": "dot1dPortGarpTable",
        "field": "dot1dPortGarpEntry",
        "index_field": "dot1dBasePort",
    }
    transport = Transport({("P-BRIDGE-MIB", "dot1dPortGarpTable"): [{"dot1dBasePort": "1"}]})
    drv = MOPSDriver(
        transport,
        attr_types={"dot1dportgarpentry": "string"},
        attr_syntaxes={"dot1dportgarpentry": "Dot1dPortGarpEntry"},
    )
    with pytest.raises(ConversionError, match="not a readable MOPS object"):
        drv.gather([("dot1dportgarpentry", source)], {})
    assert transport.client.queries == []
