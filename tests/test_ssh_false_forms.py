"""SSH False forms conformance & CLI-reference proof (#420)."""

import glob
import os
import pytest
import yaml
from hypothesis import given, settings, strategies as st

from crude_engine.engine import crude
from crude_engine.engine.crude import ConversionError
from crude_engine.engine.interpreter import FeatureEngine

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIRE_DIR = os.path.join(REPO_ROOT, "crude_engine", "wire")

# Action-only SSH commands with no CLI negation (explicitly signalled-reject on boolean write)
UNPROVEN_ACTION_ONLY = {
    ("filemgmt", "hm2fmprofileactive"),  # §10.2.12 config profile select (no_form=None)
}


class FakeSSHTransport:
    def __init__(self):
        self.commands = []
        self.levels = []

    def navigate_to(self, level, params=None):
        self.levels.append((level, dict(params or {})))

    def cli(self, cmd, cmd_verify=None):
        self.commands.append(cmd)
        return ""


def _iter_ssh_boolean_writes():
    for base_path in sorted(glob.glob(os.path.join(WIRE_DIR, "*.yaml"))):
        fn = os.path.basename(base_path)[:-5]
        with open(base_path, encoding="utf-8") as fh:
            base = yaml.safe_load(fh) or {}
        ov_path = os.path.join(WIRE_DIR, "ssh", f"{fn}.yaml")
        ov = {}
        if os.path.exists(ov_path):
            with open(ov_path, encoding="utf-8") as fh:
                ov = yaml.safe_load(fh) or {}
        vmaps = dict(base.get("value_maps") or {})
        vmaps.update(ov.get("value_maps") or {})
        attrs = {}
        for k, v in (base.get("attributes") or {}).items():
            attrs[k] = dict(v) if isinstance(v, dict) else {}
            attrs[k]["sources"] = dict(attrs[k].get("sources") or {})
        for k, v in (ov.get("attributes") or {}).items():
            if k in attrs and isinstance(v, dict):
                attrs[k]["sources"].update(v.get("sources") or {})
                for kk, vv in v.items():
                    if kk != "sources":
                        attrs[k][kk] = vv
        for aname, adef in attrs.items():
            ssrc = (adef.get("sources") or {}).get("ssh")
            if not isinstance(ssrc, dict):
                continue
            wsrc = ssrc.get("write")
            if not isinstance(wsrc, dict) or not wsrc.get("command"):
                continue
            is_bool = adef.get("type") == "boolean"
            mops_vm = (adef.get("sources") or {}).get("mops", {}).get("value_map")
            if isinstance(mops_vm, str) and mops_vm in vmaps:
                if all(isinstance(vv, bool) for vv in vmaps[mops_vm].values()):
                    is_bool = True
            if is_bool or wsrc.get("negate") or wsrc.get("polarity"):
                yield fn, aname, wsrc


# ---------------------------------------------------------------------------
# 1. Polarity vocabularies in crude_matrix.yaml
# ---------------------------------------------------------------------------

def test_polarity_vocabularies_bijective_and_roundtrip():
    expected = {"enable_disable", "enabled_disabled", "on_off", "true_false", "yes_no"}
    assert expected.issubset(set(crude.POLARITY_VOCABULARIES.keys()))
    for name, pair in crude.POLARITY_VOCABULARIES.items():
        assert pair[True] != pair[False]
        for b in (True, False):
            word = crude.apply_polarity(b, name, direction="ingress")
            assert word == pair[b]
            back = crude.apply_polarity(word, name, direction="egress")
            assert back is b


@pytest.mark.parametrize("bad", [None, "", "maybe", 1, 0, 2, 3.14, [], {}, b"\x00"])
def test_polarity_strictly_rejects_invalid_inputs(bad):
    with pytest.raises(ConversionError):
        crude.apply_polarity(bad, "enable_disable", direction="ingress")
    with pytest.raises(ConversionError):
        crude.apply_polarity(bad, "enable_disable", direction="egress")


@settings(max_examples=30)
@given(
    pname=st.sampled_from(["enable_disable", "enabled_disabled", "on_off", "true_false", "yes_no"]),
    b=st.booleans(),
)
def test_hypothesis_polarity_roundtrip(pname, b):
    word = crude.apply_polarity(b, pname, direction="ingress")
    assert crude.apply_polarity(word, pname, direction="egress") is b


# ---------------------------------------------------------------------------
# 2. Exhaustive table-driven proof over every SSH boolean write
# ---------------------------------------------------------------------------

def test_all_ssh_boolean_writes_have_distinct_true_false_forms():
    from crude_engine.drivers.ssh_driver import SSHGatherDriver as SSHDriver
    proven = 0
    unproven = 0
    for fn, aname, wsrc in _iter_ssh_boolean_writes():
        cmd_tpl = wsrc["command"]
        assert "if value" not in cmd_tpl, f"{fn}::{aname} still uses embedded conditional: {cmd_tpl}"
        tokens = {"_row_index": "1", "vrid": "10", "index": "1"}
        if (fn, aname) in UNPROVEN_ACTION_ONLY:
            unproven += 1
            for b in (True, False):
                with pytest.raises(ConversionError):
                    crude.render_ssh_boolean_command(
                        wsrc, b, tokens, field=aname, apply_tokens_fn=SSHDriver._apply_tokens)
            continue

        assert wsrc.get("negate") or wsrc.get("polarity"), (
            f"{fn}::{aname} missing declarative negate or polarity False form"
        )
        t_cmd = crude.render_ssh_boolean_command(
            wsrc, True, tokens, field=aname, apply_tokens_fn=SSHDriver._apply_tokens)
        f_cmd = crude.render_ssh_boolean_command(
            wsrc, False, tokens, field=aname, apply_tokens_fn=SSHDriver._apply_tokens)
        assert t_cmd != f_cmd, f"{fn}::{aname} True and False rendered identically: {t_cmd}"
        assert "True" not in t_cmd and "False" not in f_cmd, (
            f"{fn}::{aname} leaked Python bool literal: {t_cmd!r} / {f_cmd!r}"
        )
        if wsrc.get("negate") is True:
            assert f_cmd == f"no {t_cmd}", f"{fn}::{aname} expected no-form, got {f_cmd!r}"
        elif wsrc.get("polarity"):
            pair = crude.POLARITY_VOCABULARIES[wsrc["polarity"]]
            assert pair[True] in t_cmd and pair[False] in f_cmd
        proven += 1

    assert proven == 69, f"expected 69 proven SSH boolean writes, got {proven}"
    assert unproven == 1


# ---------------------------------------------------------------------------
# 3. End-to-end SSH setter proof (proven-live + CLI-ref targets)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("method,kwargs_t,kwargs_f,expected_t,expected_f", [
    (
        "set_arp_inspection",
        {"validate_src_mac": True},
        {"validate_src_mac": False},
        "ip arp-inspection verify src-mac",
        "no ip arp-inspection verify src-mac",
    ),
    (
        "set_hidiscovery",
        {"blinking": True},
        {"blinking": False},
        "network hidiscovery blinking",
        "no network hidiscovery blinking",
    ),
    (
        "set_hidiscovery",
        {"enabled": True},
        {"enabled": False},
        "network hidiscovery operation enable",
        "network hidiscovery operation disable",
    ),
    (
        "set_rstp",
        {"bpdu_guard": True},
        {"bpdu_guard": False},
        "spanning-tree bpdu-guard",
        "no spanning-tree bpdu-guard",
    ),
    (
        "set_dhcp_snooping",
        {"enabled": True},
        {"enabled": False},
        "ip dhcp-snooping mode",
        "no ip dhcp-snooping mode",
    ),
    (
        "set_vrrp",
        {"enabled": True},
        {"enabled": False},
        "ip vrrp operation",
        "no ip vrrp operation",
    ),
    (
        "set_dns",
        {"enabled": True},
        {"enabled": False},
        "dns client adminstate",
        "no dns client adminstate",
    ),
    (
        "set_ntp",
        {"enabled": True},
        {"enabled": False},
        "sntp client operation",
        "no sntp client operation",
    ),
    (
        "set_syslog",
        {"enabled": True},
        {"enabled": False},
        "logging syslog operation",
        "no logging syslog operation",
    ),
    (
        "set_port_security",
        {"global_enabled": True},
        {"global_enabled": False},
        "port-security operation",
        "no port-security operation",
    ),
    (
        "set_devsec",
        {"mon_https_cert_warning": True},
        {"mon_https_cert_warning": False},
        "security-status monitor https-certificate",
        "no security-status monitor https-certificate",
    ),
])
def test_ssh_setter_renders_true_and_false_commands_and_traces(
    method, kwargs_t, kwargs_f, expected_t, expected_f
):
    engine = FeatureEngine()
    tr_t = FakeSSHTransport()
    engine.execute(method, "ssh", tr_t, is_setter=True, trace=True, **kwargs_t)
    assert tr_t.commands == [expected_t]
    ev_t = [e for e in (engine.last_trace or []) if e.get("check") == "ssh_render"]
    assert ev_t and ev_t[-1]["command"] == expected_t and ev_t[-1]["result"] == "pass"

    tr_f = FakeSSHTransport()
    engine.execute(method, "ssh", tr_f, is_setter=True, trace=True, **kwargs_f)
    assert tr_f.commands == [expected_f]
    ev_f = [e for e in (engine.last_trace or []) if e.get("check") == "ssh_render"]
    assert ev_f and ev_f[-1]["command"] == expected_f and ev_f[-1]["result"] == "pass"


@pytest.mark.parametrize("bad_val", ["yes", "no", "enabled", "disabled", 1, 0, 2, "", 3.14, [], {}])
def test_ssh_boolean_write_rejects_non_bool_with_zero_commands_sent(bad_val):
    engine = FeatureEngine()
    tr = FakeSSHTransport()
    with pytest.raises(ConversionError):
        engine.execute("set_arp_inspection", "ssh", tr, is_setter=True, validate_src_mac=bad_val)
    assert tr.commands == []


def test_ssh_vrrp_instance_admin_state_uses_enable_and_disable():
    engine = FeatureEngine()
    tr_up = FakeSSHTransport()
    engine.execute("set_vrrp_instance", "ssh", tr_up, is_setter=True, index={"vrid": 10}, admin_state="up")
    assert tr_up.commands == ["ip vrrp enable 10"]

    tr_dn = FakeSSHTransport()
    engine.execute("set_vrrp_instance", "ssh", tr_dn, is_setter=True, index={"vrid": 10}, admin_state="down")
    assert tr_dn.commands == ["ip vrrp disable 10"]


def test_ssh_missing_write_does_not_fall_back_to_read_command():
    """Never send a read/show command when an SSH write definition is absent."""
    from crude_engine.drivers.ssh_driver import SSHGatherDriver as SSHDriver
    from crude_engine.engine.interpreter import WireContext
    tr = FakeSSHTransport()
    drv = SSHDriver(tr)
    wctx = WireContext(
        wire_def={}, wire_attr={"type": "boolean", "syntax": "TruthValue", "access": "ru"},
        proto_src={"read": {"command": "show fake status"}},
        value_maps={}, access="ru", wire_name="fake_attr", wire_source="fake", syntax="TruthValue", schema_type="boolean", validation={},
    )
    with pytest.raises(ValueError, match="SSH write not declared"):
        drv.dispatch_batch([("fake_attr", True, wctx)])
    assert tr.commands == []
