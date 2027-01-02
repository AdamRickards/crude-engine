"""MOPS get_mrp: hm2MrpDomainID is a 16-octet UUID, not text.

The MOPS key_tag was to_hex_decode (UTF-8 text decode), which turned the binary
UUID ff*16 into replacement characters and broke the wire round trip.
"""

import copy
import glob
import os

import yaml
from hypothesis import given, settings, strategies as st

from crude_engine.engine import crude
from crude_engine.engine.interpreter import FeatureEngine

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIRE = os.path.join(REPO_ROOT, "crude_engine", "wire")

RESPONSE = {"HM2-L2REDUNDANCY-MIB": {"hm2MrpEntry": [{
    "hm2MrpDomainID": "ff ff ff ff ff ff ff ff ff ff ff ff ff ff ff ff",
    "hm2MrpDomainName": "", "hm2MrpMRMPriority": "32768", "hm2MrpRecoveryDelay": "2",
    "hm2MrpRingOperState": "1", "hm2MrpRingport1IfIndex": "29",
    "hm2MrpRingport1OperState": "4", "hm2MrpRingport2FixedBackup": "2",
    "hm2MrpRingport2IfIndex": "30", "hm2MrpRingport2OperState": "4",
    "hm2MrpRoleAdminState": "2", "hm2MrpRowStatus": "1", "hm2MrpVlanID": "100"}],
    "hm2MrpMibGroup": [{"hm2MrpFastMrp": "2"}]},
    "IF-MIB": {"ifXEntry": [{"ifIndex": "29", "ifName": "31 2f 32 39"},
                           {"ifIndex": "30", "ifName": "31 2f 33 30"}]}}


class FakeMOPSClient:
    def __init__(self, response):
        self.response = response

    def get_multi(self, queries, decode_strings=False):
        return copy.deepcopy(self.response)

    def get(self, mib, node, attributes, decode_strings=True):
        return copy.deepcopy(self.response)


class FakeMOPS:
    def __init__(self, response):
        self.client = FakeMOPSClient(response)

    def _get_path(self, path, attributes, decode_strings=False):
        return self.client.get(None, None, attributes, decode_strings=decode_strings)

    def _walk_columns(self, mib, table, attributes, decode_strings=False):
        return self.client.get(mib, table, attributes, decode_strings=decode_strings)


def _hex(octets):
    return " ".join(f"{b:02x}" for b in octets)


def _colon(octets):
    return ":".join(f"{b:02x}" for b in octets)


def read_mrp(domain_octets):
    resp = copy.deepcopy(RESPONSE)
    resp["HM2-L2REDUNDANCY-MIB"]["hm2MrpEntry"][0]["hm2MrpDomainID"] = _hex(domain_octets)
    eng = FeatureEngine()
    eng.context = {"ifindex_map": {}, "bridge_port_map": {}, "device_info": {}}
    resolved = eng.resolve_intent("get_mrp", trace=True)
    result = eng.execute_resolved(resolved, "mops", FakeMOPS(resp))
    return result, eng.last_trace or []


def test_default_domain_uuid_key_is_colon_hex():
    result, trace = read_mrp([0xFF] * 16)
    assert list(result) == ["ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff:ff"]
    assert result[list(result)[0]]["operation"] is True
    key_events = [e for e in trace if e.get("gate") == 2 and e.get("converter") == "to_hex_decode"]
    assert not key_events


@settings(max_examples=50, derandomize=True, deadline=None)
@given(octets=st.lists(st.integers(min_value=0, max_value=255), min_size=16, max_size=16))
def test_hypothesis_domain_uuid_key_round_trips(octets):
    result, trace = read_mrp(octets)
    assert list(result) == [_colon(octets)]
    fails = [e for e in trace if e.get("gate") == 2 and e.get("result") == "fail"]
    assert not fails, fails
    assert not [e for e in trace if e.get("converter") == "to_hex_decode"]
    # crude_octet egress is reversible back to the recorded wire bytes.
    wire = _hex(octets)
    user = crude.resolve("crude_octet", wire, ctx={"_direction": "egress"})
    back = crude.resolve("crude_octet", user, ctx={"_direction": "ingress"})
    assert back == wire


def test_every_mrp_domain_id_index_uses_crude_octet_on_mops():
    seen = 0
    for path in glob.glob(os.path.join(WIRE, "*.yaml")):
        data = yaml.safe_load(open(path, encoding="utf-8")) or {}
        for attr in (data.get("attributes") or {}).values():
            if not isinstance(attr, dict):
                continue
            src = (attr.get("sources") or {}).get("mops")
            if not isinstance(src, dict):
                continue
            read = src.get("read") if isinstance(src.get("read"), dict) else src
            if read.get("index_field") == "hm2MrpDomainID":
                seen += 1
                assert read.get("key_tag") == "crude_octet", (path, read)
    assert seen >= 27
