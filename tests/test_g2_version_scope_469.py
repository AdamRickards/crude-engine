"""G2 support for the HiOS MIB release catalog and requires scope (#469)."""

import os
import shutil

import pytest
import yaml

from crude_engine.engine.crude import ConversionError
from crude_engine.engine.interpreter import FeatureEngine

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIRE = os.path.join(REPO, "crude_engine", "wire")


class Transport:
    def __init__(self):
        self.walks = []
        self.sets = []

    def _walk_sync(self, oid):
        self.walks.append(str(oid))
        return {"1": "1"}

    def _get_scalar_sync(self, oid):
        return "1"

    def _get_scalars_sync(self, *oids):
        return {str(o): "1" for o in oids}

    def _walk_columns_sync(self, oid_map):
        return {}

    def _set_oids_sync(self, *pairs):
        self.sets.extend(pairs)


def _engine(tmp_path, requires=None, scope=True, device=None):
    wire_dir = tmp_path / "wire"
    shutil.copytree(WIRE, wire_dir)
    if scope:
        (wire_dir / "_scope.yaml").write_text(yaml.safe_dump({
            "vendor": "hirschmann",
            "platform": "hios",
            "sw_version": {"min": "07.1.10", "max": "10.4.00"},
        }))
    fan_path = wire_dir / "fan.yaml"
    doc = yaml.safe_load(fan_path.read_text())
    if requires is not None:
        doc["attributes"]["hm2fanmgmtstatus"]["requires"] = requires
    fan_path.write_text(yaml.safe_dump(doc, sort_keys=False))
    if requires is not None:
        qos_path = wire_dir / "p-bridge.yaml"
        qos = yaml.safe_load(qos_path.read_text())
        qos["attributes"]["dot1dportdefaultuserpriority"]["requires"] = requires
        qos_path.write_text(yaml.safe_dump(qos, sort_keys=False))
    engine = FeatureEngine(wire_dir=str(wire_dir))
    engine.context["device_info"] = device or {}
    return engine


def test_read_below_required_sw_version_is_not_supported(tmp_path):
    """A read of an attribute whose sw_version min is above the device version returns not_supported with the requirement and device value."""
    engine = _engine(tmp_path, {"sw_version": {"min": "08.4.01"}}, device={"sw_version": "08.0.00"})
    transport = Transport()
    out = engine.execute("get_fan_status", "snmp", transport)
    assert out["status"]["not_supported"].startswith("sw_version min 08.4.01")
    assert "08.0.00" in out["status"]["not_supported"]
    assert transport.walks == []


def test_read_in_absent_release_is_not_supported(tmp_path):
    """A read is not_supported when the device sw_version is listed in sw_version.absent."""
    engine = _engine(
        tmp_path,
        {"sw_version": {"min": "08.4.01", "absent": ["09.4.03"]}},
        device={"sw_version": "09.4.03"},
    )
    transport = Transport()
    out = engine.execute("get_fan_status", "snmp", transport)
    assert "not_supported" in out["status"]
    assert "absent" in out["status"]["not_supported"]
    assert transport.walks == []


def test_read_without_requires_stays_supported(tmp_path):
    """An attribute with no requires is read from the device when the device is inside the pack scope."""
    engine = _engine(tmp_path, None, device={"sw_version": "09.0.00"})
    transport = Transport()
    out = engine.execute("get_fan_status", "snmp", transport)
    assert "not_supported" not in str(out["status"])
    assert transport.walks


def test_write_out_of_scope_raises_before_device(tmp_path):
    """Ifn't: a write to an out-of-scope attribute raises ConversionError naming the requirement and the device value, and sends nothing."""
    engine = _engine(tmp_path, {"sw_version": {"min": "08.4.01"}}, device={"sw_version": "08.0.00"})
    transport = Transport()
    with pytest.raises(ConversionError, match="08.4.01.*08.0.00|08.0.00.*08.4.01"):
        engine.execute("set_qos", "snmp", transport, is_setter=True, default_priority=1)


def test_read_below_required_sw_level_is_not_supported(tmp_path):
    """A read is not_supported when the device sw_level is below the required minimum level."""
    engine = _engine(tmp_path, {"sw_level": "L3S"}, device={"sw_version": "09.0.00", "sw_level": "L2S"})
    transport = Transport()
    out = engine.execute("get_fan_status", "snmp", transport)
    assert "sw_level L3S" in out["status"]["not_supported"]
    assert "L2S" in out["status"]["not_supported"]
    assert transport.walks == []


def test_read_excluded_hw_type_is_not_supported(tmp_path):
    """A read is not_supported when the device hw_type matches an hw_type exclude pattern."""
    engine = _engine(tmp_path, {"hw_type": {"exclude": ["excluded-model"]}}, device={"sw_version": "09.0.00", "hw_type": "excluded-model"})
    transport = Transport()
    out = engine.execute("get_fan_status", "snmp", transport)
    assert "hw_type exclude" in out["status"]["not_supported"]
    assert transport.walks == []


def test_write_in_scope_is_not_rejected_as_not_supported(tmp_path):
    """Ifn't twin of the scope check: a write whose requires are met is not rejected as not_supported."""
    engine = _engine(tmp_path, {"sw_version": {"min": "08.4.01"}}, device={"sw_version": "09.0.00"})
    transport = Transport()
    try:
        engine.execute("set_qos", "snmp", transport, is_setter=True, default_priority=1)
    except ConversionError as exc:
        assert "not_supported" not in str(exc)


def test_create_out_of_scope_raises_before_device(tmp_path):
    """Ifn't: a create whose RowStatus attribute is out of scope raises ConversionError naming the requirement and the device value."""
    engine = _engine(tmp_path, None, device={"sw_version": "08.0.00"})
    path = tmp_path / "wire" / "l2redundancy.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["attributes"]["hm2mrprowstatus"]["requires"] = {"sw_version": {"min": "08.4.01"}}
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    engine = FeatureEngine(wire_dir=str(tmp_path / "wire"))
    engine.context["device_info"] = {"sw_version": "08.0.00"}
    transport = Transport()
    with pytest.raises(ConversionError, match="08\\.4\\.01"):
        engine.execute("create_mrp", "snmp", transport, is_setter=True)
    assert transport.sets == []
