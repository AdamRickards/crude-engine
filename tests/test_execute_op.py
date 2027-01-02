"""Offline proof: interpreter support for the execute method type (#460).

Covers the four interpreter changes #460 asks of the engine:
1. field-based create/delete (no RowStatus, no linked tables) is a direct write
2. inferred-direction callers treat execute as a write
3. capabilities report execute methods as execute, not read
4. selector-only execute gets its trigger from schema/wire, or raises

Each positive test has a negative twin that asserts a signalled error.
Guards (tests that also pass on the #460 head) say in their docstring what
regression they guard. Fake transports only; no device is contacted.
"""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from crude_engine import FeatureEngine
from crude_engine.engine.crude import ConversionError

PROTOCOLS = ("mops", "snmp")
MAC = "00:11:22:33:44:55"


class FakeMOPSTransport:
    def __init__(self):
        self.calls = []

    def _apply_set(self, mib, node, values, index=None):
        self.calls.append({
            "node": node,
            "values": {k: str(v) for k, v in dict(values).items()},
            "index": dict(index) if isinstance(index, dict) else index,
        })
        return True

    def get_multi(self, queries):
        return {}


class FakeSNMPTransport:
    def __init__(self):
        self.sets = []

    def _set_oids_sync(self, *pairs):
        self.sets.append([(str(o), str(v)) for o, v in pairs])
        return True

    def _walk_sync(self, oid):
        return {}


def transport(protocol):
    return FakeMOPSTransport() if protocol == "mops" else FakeSNMPTransport()


def writes(t):
    """Flat list of (target, value) pairs written through the fake transport."""
    if isinstance(t, FakeMOPSTransport):
        return [(k, v) for c in t.calls for k, v in c["values"].items()]
    return [pair for batch in t.sets for pair in batch]


def written_values(t):
    return [v for _, v in writes(t)]


# ---------------------------------------------------------------------------
# 1. Field-based create/delete goes to a direct write, not the RowStatus CRUD path
# ---------------------------------------------------------------------------

FIELD_CRUD = [
    ("create_port_security", {"interface": "1/1", "mac_add": MAC},
     "hm2AgentPortSecurityMACAddressAdd", "1.3.6.1.4.1.248.12.20.1.2.1.8"),
    ("delete_port_security", {"interface": "1/1", "mac_remove": MAC},
     "hm2AgentPortSecurityMACAddressRemove", "1.3.6.1.4.1.248.12.20.1.2.1.9"),
    ("delete_profile", {"index": 1, "profile_action": 2},
     "hm2FMProfileAction", "1.3.6.1.4.1.248.11.21.1.1.1.1.6"),
]

FIELD_CRUD_BAD = [
    ("create_port_security", {"interface": "1/1", "mac_add": 12345}),
    ("delete_port_security", {"interface": "1/1", "mac_remove": 12345}),
    ("delete_profile", {"index": 1, "profile_action": "nonsense"}),
]


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,field,oid", FIELD_CRUD,
                         ids=[c[0] for c in FIELD_CRUD])
def test_field_based_create_delete_is_direct_write(protocol, method, kwargs, field, oid):
    """A create/delete without row_status or linked_tables writes its declared field directly and returns True."""
    engine = FeatureEngine()
    t = transport(protocol)
    result = engine.execute(method, protocol, t, is_setter=True, **kwargs)
    assert result is True
    targets = [k for k, _ in writes(t)]
    assert len(targets) == 1, writes(t)
    if protocol == "mops":
        assert targets[0] == field
    else:
        assert targets[0].startswith(oid + ".")
    # No RowStatus column is written for these methods.
    assert not any("RowStatus" in k for k in targets)


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs", FIELD_CRUD_BAD,
                         ids=[c[0] for c in FIELD_CRUD_BAD])
def test_field_based_create_delete_bad_value_raises(protocol, method, kwargs):
    """Negative twin: a wrongly typed value on a field-based create/delete raises ConversionError and writes nothing."""
    engine = FeatureEngine()
    t = transport(protocol)
    with pytest.raises(ConversionError, match="rejected"):
        engine.execute(method, protocol, t, is_setter=True, **kwargs)
    assert writes(t) == []


@pytest.mark.parametrize("protocol", PROTOCOLS)
def test_row_status_create_still_uses_crud(protocol):
    """Guard: a create that declares row_status still goes through the RowStatus CRUD path and writes createAndGo (4)."""
    engine = FeatureEngine()
    t = transport(protocol)
    assert engine.execute("create_vlan", protocol, t, is_setter=True, vlan_id=3999) is True
    assert written_values(t) == ["4"]


def test_crud_row_status_predicate():
    """row_status or linked_tables marks a CRUD lifecycle; a create/delete with neither is field-based."""
    engine = FeatureEngine()
    assert engine._crud_uses_row_status({"type": "create", "row_status": "vlan_status"})
    assert engine._crud_uses_row_status({"type": "create", "linked_tables": [{"row_status": "x"}]})
    assert not engine._crud_uses_row_status({"type": "delete", "fields": ["profile_action"]})


# ---------------------------------------------------------------------------
# 2. Inferred-direction callers treat execute as a write
# ---------------------------------------------------------------------------

EXECUTE_CALLS = [
    ("clear_interface_statistics", {"flush_statistics": "flushPortStats"}, "2"),
    ("auto_disable_reset", {"index": "1/1", "auto_disable_reset": True}, "1"),
]

EXECUTE_BAD = [
    ("clear_interface_statistics", {"flush_statistics": "nonsense"}, "nonsense"),
    ("clear_interface_statistics", {"flush_statistics": 2}, "2"),
    ("auto_disable_reset", {"index": "1/1", "auto_disable_reset": "nonsense"}, "nonsense"),
]


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,wire_value", EXECUTE_CALLS,
                         ids=[c[0] for c in EXECUTE_CALLS])
def test_execute_inferred_direction_is_write(protocol, method, kwargs, wire_value):
    """An execute call that leaves is_setter at its default resolves to ingress and writes the trigger."""
    engine = FeatureEngine()
    resolved = engine.resolve_intent(method, **kwargs)
    assert resolved.direction == "ingress"

    t = transport(protocol)
    result = engine.execute(method, protocol, t, **kwargs)  # is_setter left at default
    assert result is True
    assert written_values(t) == [wire_value]


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,bad", EXECUTE_BAD,
                         ids=["clear-garbage", "clear-numeric-wire-key", "reset-garbage"])
def test_execute_inferred_bad_trigger_raises(protocol, method, kwargs, bad):
    """Negative twin: an inferred-direction execute with a garbage or wrong-label trigger raises ConversionError and writes nothing."""
    engine = FeatureEngine()
    t = transport(protocol)
    with pytest.raises(ConversionError, match="rejected .?" + bad):
        engine.execute(method, protocol, t, **kwargs)
    assert writes(t) == []


def test_read_methods_keep_inferred_egress():
    """Guard: read methods still resolve to egress when is_setter is left at its default."""
    engine = FeatureEngine()
    assert engine.resolve_intent("get_interfaces").direction == "egress"
    assert engine.resolve_intent("get_profiles").direction == "egress"


# ---------------------------------------------------------------------------
# 3. Capabilities report execute as execute
# ---------------------------------------------------------------------------

def test_capabilities_report_execute_not_read():
    """get_capabilities lists execute methods under crude.execute with feature type execute, not read."""
    caps = FeatureEngine().get_capabilities()
    crude = caps["crude"]
    for method in ("clear_interface_statistics", "auto_disable_reset"):
        assert method in crude["execute"]
        assert method not in crude["read"]
        assert caps["features"][method]["type"] == "execute"
    # Transport-level execute operations are still listed.
    assert "save_config" in crude["execute"]
    assert len(crude["execute"]) == len(set(crude["execute"]))
    assert caps["totals"]["execute"] == len(crude["execute"])


def test_capabilities_reads_and_writes_keep_their_buckets():
    """Guard: read, upsert, create and delete methods keep their own capability bucket and feature type."""
    caps = FeatureEngine().get_capabilities()
    crude = caps["crude"]
    assert "get_interfaces" in crude["read"]
    assert caps["features"]["get_interfaces"]["type"] == "read"
    assert "activate_profile" in crude["upsert"]
    assert caps["features"]["activate_profile"]["type"] == "upsert"
    assert "create_vlan" in crude["create"]
    assert "delete_vlan" in crude["delete"]
    for method in ("get_interfaces", "activate_profile", "create_vlan", "delete_vlan"):
        assert method not in crude["execute"]


# ---------------------------------------------------------------------------
# 4. Selector-only execute: trigger from the wire `trigger` declaration, else raise.
# ---------------------------------------------------------------------------

SELECTOR_ONLY = [
    ("clear_interface_statistics", {}, "flush_statistics", "hm2devmgmtactionflushportstats", "2"),
    ("auto_disable_reset", {"index": "1/1"}, "auto_disable_reset", "hm2autodisableintfreset", "1"),
]
SELECTOR_IDS = [c[0] for c in SELECTOR_ONLY]


def set_wire_trigger(engine, protocol, wire_name, label):
    """Change or remove (label=None) the wire trigger in the engine's loaded wire."""
    for key in ("devmgmt", f"devmgmt:{protocol}"):
        data = engine.load_wire("devmgmt", key.split(":")[1] if ":" in key else None)
        attr = data["attributes"][wire_name]
        if label is None:
            attr.pop("trigger", None)
        else:
            attr["trigger"] = label


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,wire_value", EXECUTE_CALLS,
                         ids=[c[0] for c in EXECUTE_CALLS])
def test_caller_supplied_trigger_is_written(protocol, method, kwargs, wire_value):
    """An execute call that passes its trigger writes that trigger value and returns True."""
    engine = FeatureEngine()
    t = transport(protocol)
    assert engine.execute(method, protocol, t, is_setter=True, **kwargs) is True
    assert written_values(t) == [wire_value]


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,field,wire_name,wire_value", SELECTOR_ONLY, ids=SELECTOR_IDS)
@pytest.mark.parametrize("setter", [True, False], ids=["explicit", "inferred"])
def test_selector_only_execute_writes_declared_trigger(protocol, method, kwargs, field, wire_name, wire_value, setter):
    """A selector-only execute writes the wire value of the declared trigger label (flushPortStats -> 2, true -> 1)."""
    engine = FeatureEngine()
    t = transport(protocol)
    assert engine.execute(method, protocol, t, is_setter=setter, **kwargs) is True
    assert written_values(t) == [wire_value]


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,field,wire_name,wire_value", SELECTOR_ONLY, ids=SELECTOR_IDS)
def test_selector_only_execute_undeclared_trigger_raises(protocol, method, kwargs, field, wire_name, wire_value):
    """Negative twin: a selector-only execute whose wire attribute declares no trigger raises ValueError and writes nothing."""
    engine = FeatureEngine()
    set_wire_trigger(engine, protocol, wire_name, None)
    t = transport(protocol)
    with pytest.raises(ValueError, match="no trigger value declared for '" + field):
        engine.execute(method, protocol, t, is_setter=True, **kwargs)
    assert writes(t) == []


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,field,wire_name,wire_value", SELECTOR_ONLY, ids=SELECTOR_IDS)
def test_selector_only_execute_wrong_label_raises(protocol, method, kwargs, field, wire_name, wire_value):
    """Negative twin: a selector-only execute whose declared trigger is not a valid label or boolean raises ConversionError and writes nothing."""
    engine = FeatureEngine()
    set_wire_trigger(engine, protocol, wire_name, "notALabel")
    t = transport(protocol)
    with pytest.raises(ConversionError, match="rejected 'notALabel'"):
        engine.execute(method, protocol, t, is_setter=True, **kwargs)
    assert writes(t) == []


def drop_flush_value_map(engine, protocol):
    """Remove the protocol value_map from the flush action attribute in the loaded wire."""
    for proto in (None, protocol):
        data = engine.load_wire("devmgmt", proto)
        for source in data["attributes"]["hm2devmgmtactionflushportstats"]["sources"].values():
            source.pop("value_map", None)


MISSING_FROM_MAP = [
    ("label-not-in-map", lambda e, p: set_wire_trigger(e, p, "hm2devmgmtactionflushportstats", "flushAll")),
    ("value-map-removed", drop_flush_value_map),
]


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("case,mutate", MISSING_FROM_MAP, ids=[c[0] for c in MISSING_FROM_MAP])
def test_selector_only_execute_label_missing_from_value_map_raises(protocol, case, mutate):
    """Negative twin: a declared enum trigger label that the value_map cannot map raises ConversionError and writes nothing."""
    engine = FeatureEngine()
    mutate(engine, protocol)
    t = transport(protocol)
    with pytest.raises(ConversionError, match="flushPortStats|flushAll"):
        engine.execute("clear_interface_statistics", protocol, t, is_setter=True)
    assert writes(t) == []


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,bad", EXECUTE_BAD,
                         ids=["clear-garbage", "clear-numeric-wire-key", "reset-garbage"])
def test_caller_supplied_bad_trigger_raises(protocol, method, kwargs, bad):
    """Negative twin: an explicit execute with a garbage or wrong-label trigger raises ConversionError and writes nothing."""
    engine = FeatureEngine()
    t = transport(protocol)
    with pytest.raises(ConversionError, match="rejected .?" + bad):
        engine.execute(method, protocol, t, is_setter=True, **kwargs)
    assert writes(t) == []
