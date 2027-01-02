"""Offline proof: interpreter support for the execute method type (#460).

Covers the four interpreter changes #460 asks of the engine:
1. field-based create/delete (no RowStatus, no linked tables) is a direct write
2. inferred-direction callers treat execute as a write
3. capabilities report execute methods as execute, not read
4. selector-only execute gets its trigger from schema/wire, or raises

Fake transports only; no device is contacted.
"""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from crude_engine import FeatureEngine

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


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,field,oid", FIELD_CRUD,
                         ids=[c[0] for c in FIELD_CRUD])
def test_field_based_create_delete_is_direct_write(protocol, method, kwargs, field, oid):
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
def test_row_status_create_still_uses_crud(protocol):
    engine = FeatureEngine()
    t = transport(protocol)
    assert engine.execute("create_vlan", protocol, t, is_setter=True, vlan_id=3999) is True
    assert written_values(t) == ["4"]


def test_crud_row_status_predicate():
    engine = FeatureEngine()
    assert engine._crud_uses_row_status({"type": "create", "row_status": "vlan_status"})
    assert engine._crud_uses_row_status({"type": "create", "linked_tables": [{"row_status": "x"}]})
    assert not engine._crud_uses_row_status({"type": "delete", "fields": ["profile_action"]})


# ---------------------------------------------------------------------------
# 2. Inferred-direction callers treat execute as a write
# ---------------------------------------------------------------------------

EXECUTE_CALLS = [
    ("clear_interface_statistics", {"flush_statistics": 2}, "2"),
    ("auto_disable_reset", {"index": "1/1", "auto_disable_reset": True}, "1"),
]


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,wire_value", EXECUTE_CALLS,
                         ids=[c[0] for c in EXECUTE_CALLS])
def test_execute_inferred_direction_is_write(protocol, method, kwargs, wire_value):
    engine = FeatureEngine()
    resolved = engine.resolve_intent(method, **kwargs)
    assert resolved.direction == "ingress"

    t = transport(protocol)
    result = engine.execute(method, protocol, t, **kwargs)  # is_setter left at default
    assert result is True
    assert written_values(t) == [wire_value]


def test_read_methods_keep_inferred_egress():
    engine = FeatureEngine()
    assert engine.resolve_intent("get_interfaces").direction == "egress"
    assert engine.resolve_intent("get_profiles").direction == "egress"


# ---------------------------------------------------------------------------
# 3. Capabilities report execute as execute
# ---------------------------------------------------------------------------

def test_capabilities_report_execute_not_read():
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
    # Reads are unchanged in kind.
    assert caps["features"]["get_interfaces"]["type"] == "read"


# ---------------------------------------------------------------------------
# 4. Selector-only execute: trigger from schema/wire, else raise.
# No schema or wire key declares a trigger value today, so selector-only
# calls raise instead of writing an invented default or returning False.
# ---------------------------------------------------------------------------

SELECTOR_ONLY = [
    ("clear_interface_statistics", {}, "flush_statistics"),
    ("auto_disable_reset", {"index": "1/1"}, "auto_disable_reset"),
]


@pytest.mark.parametrize("protocol", PROTOCOLS)
@pytest.mark.parametrize("method,kwargs,trigger", SELECTOR_ONLY,
                         ids=[c[0] for c in SELECTOR_ONLY])
@pytest.mark.parametrize("setter", [True, False], ids=["explicit", "inferred"])
def test_selector_only_execute_without_declared_trigger_raises(protocol, method, kwargs, trigger, setter):
    engine = FeatureEngine()
    t = transport(protocol)
    with pytest.raises(ValueError, match="no trigger value declared for " + trigger):
        engine.execute(method, protocol, t, is_setter=setter, **kwargs)
    assert writes(t) == []


@pytest.mark.parametrize("protocol", PROTOCOLS)
def test_caller_supplied_trigger_is_kept_and_strict(protocol):
    engine = FeatureEngine()
    t = transport(protocol)
    assert engine.execute("clear_interface_statistics", protocol, t, flush_statistics=2) is True
    assert written_values(t) == ["2"]

    t = transport(protocol)
    with pytest.raises(Exception, match="nonsense"):
        engine.execute("clear_interface_statistics", protocol, t, flush_statistics="nonsense")
    assert writes(t) == []
