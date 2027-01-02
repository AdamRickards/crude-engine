"""SSH reads that strict Gate 2 rejected: profiles, syslog servers, MRP.

Fixtures are the recorded CLI output shapes (addresses replaced by documentation
ranges). Each test runs the real engine over a fake SSH transport.
"""

import os

import pytest
import yaml

from crude_engine.engine.interpreter import FeatureEngine
from crude_engine.engine.crude import ConversionError

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SSH_WIRE = os.path.join(REPO_ROOT, "crude_engine", "wire", "ssh")

PROFILES = (
    "\nIndex   Name                                      Date & Time (UTC)    SW-Rel.\n"
    "Active  Fingerprint                               FP verified\n"
    "        Encrypted    Key verified\n"
    "------  -----------  ---------------------------  -------------------  ---------\n"
    "  1     config                                    2026-07-30 02:51:19  010.3.6\n"
    " [x]    8237E064E586F6F6569D3D70B133E7EC3BF0BE41  {fp}        \n"
    "        no           no            \n"
)

SYSLOG_HOST = (
    '\n'
    'No.  Server IP address/Hostname                   Port    Min. Severity\n'
    '     Transport type                               Active  Type\n'
    '---  -------------------------------------------  ------  -------------\n'
    '  1  192.0.2.10                                      514  {sev} \n'
    '     {transport}                                             [x]  systemlog    \n'
    '\n'
    '\n'
)
MRP = (
    "\nMRP configuration settings\n--------------------------\n"
    "FastMRP supported...........................{fast}\n"
    "Domain ID...................................255.255.255.255.255.255.255.255.255.255.255.255.255.255.255.255 (Default)\n"
    "Domain name.................................\n"
    "Port number, Primary........................1/29\n"
    "Port number, Secondary......................1/30\n"
    "Mode (administrative setting)...............manager\n"
    "Recovery delay..............................200ms\n"
    "Advanced mode (react on link change)........enabled\n"
    "Manager priority............................32768\n"
    "VLAN ID.....................................100\n"
    "Operation...................................{op}\n"
)


class FakeSSH:
    def __init__(self, outputs):
        self.outputs = outputs

    def cli(self, commands, encoding="text", cmd_verify=None):
        return {commands: self.outputs.get(commands, "")}

    def navigate_to(self, target, params=None):
        pass

    def infer_level(self, command):
        return "user"


def run(method, outputs):
    eng = FeatureEngine()
    eng.context = {"ifindex_map": {}, "bridge_port_map": {}, "device_info": {}}
    return eng.execute(method, "ssh", FakeSSH(outputs))


def traced(method, outputs):
    """Return Gate 2 trace events (convert / value_map) for a read."""
    eng = FeatureEngine()
    eng.context = {"ifindex_map": {}, "bridge_port_map": {}, "device_info": {}}
    resolved = eng.resolve_intent(method, trace=True)
    eng.execute_resolved(resolved, "ssh", FakeSSH(outputs))
    return [e for e in eng.last_trace or [] if e.get("gate") == 2]


def _maps(fname):
    with open(os.path.join(SSH_WIRE, fname), encoding="utf-8") as fh:
        return (yaml.safe_load(fh) or {}).get("value_maps") or {}


def _one_to_one(m):
    vals = [str(v) for v in m.values()]
    return len(vals) == len(set(vals))


SEVERITIES = ["emergency", "alert", "critical", "error", "warning", "notice",
              "informational", "debug"]


# --- profiles: FP verified is dash column 3 of record line 1 ---

@pytest.mark.parametrize("fp,expected", [("yes", True), ("no", False)])
def test_profiles_fingerprint_verified_reads_fp_column(fp, expected):
    res = run("get_profiles", {"show config profiles nvm": PROFILES.format(fp=fp)})
    assert res[1]["fingerprint_verified"] is expected
    assert res[1]["fingerprint"] == "8237E064E586F6F6569D3D70B133E7EC3BF0BE41"


def test_profiles_fingerprint_tail_is_not_accepted_as_boolean():
    # Column 2 lands inside the 40-hex fingerprint; that must stay a reject.
    with pytest.raises(ConversionError):
        run("get_profiles", {"show config profiles nvm": PROFILES.format(fp="maybe")})


# --- syslog servers: severity and transport words ---

@pytest.mark.parametrize("sev", SEVERITIES)
@pytest.mark.parametrize("transport", ["udp", "tls"])
def test_syslog_server_words_decode(sev, transport):
    res = run("get_syslog", {
        "show logging syslog": "\nSyslog logging settings.....................disable\n",
        "show logging host": SYSLOG_HOST.format(sev=sev, transport=transport),
    })
    row = res["servers"]["1"]
    assert row["severity"] == sev
    assert row["transport"] == transport


def test_syslog_unknown_severity_word_still_rejected():
    with pytest.raises(ConversionError):
        run("get_syslog", {
            "show logging syslog": "\nSyslog logging settings.....................disable\n",
            "show logging host": SYSLOG_HOST.format(sev="verbose", transport="udp"),
        })


# --- MRP: Operation enabled/disabled, FastMRP supported yes/no ---

@pytest.mark.parametrize("op,fast,exp_op,exp_adv", [
    ("enabled", "no", True, False),
    ("disabled", "no", False, False),
    ("enabled", "yes", True, True),
])
def test_mrp_operation_and_fastmrp_decode(op, fast, exp_op, exp_adv):
    # SSH get_mrp returns {} (domain key shape), so assert the Gate 2 outputs.
    ev = traced("get_mrp", {"show mrp": MRP.format(op=op, fast=fast), "show port": ""})
    by_map = {e.get("map"): e for e in ev if e.get("check") == "value_map"}
    assert by_map["hm2mrprowstatus_ssh"]["output"] is exp_op
    assert by_map["hm2mrpfastmrp_ssh"]["output"] is exp_adv
    assert not [e for e in ev if e.get("result") == "fail"]


def test_mrp_unknown_operation_word_still_rejected():
    with pytest.raises(ConversionError):
        run("get_mrp", {"show mrp": MRP.format(op="maybe", fast="no"), "show port": ""})


def test_ssh_value_maps_are_one_to_one():
    lm = _maps("logging.yaml")
    rm = _maps("l2redundancy.yaml")
    for name, m in (("sev", lm["hm2logsyslogserverlevelupto_ssh"]),
                    ("transport", lm["hm2logsyslogservertransporttype_ssh"]),
                    ("mrp op", rm["hm2mrprowstatus_ssh"]),
                    ("fastmrp", rm["hm2mrpfastmrp_ssh"])):
        assert _one_to_one(m), name
    assert sorted(lm["hm2logsyslogserverlevelupto_ssh"]) == sorted(SEVERITIES)
