"""Tests for the HiOS MIB release catalog and requires: emit annotation.

Every positive test has an _ifnt twin that asserts a raised error or a flagged finding.
Modules are imported inside each test so the base reports a result for every test.
"""
import contextlib
import copy
import hashlib
import importlib
import io
import json
import os
import sys
import tarfile
import zipfile

import pytest
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def mod(name):
    return importlib.import_module(name)


TC = """HM2-TC-MIB DEFINITIONS ::= BEGIN
hirschmann OBJECT IDENTIFIER ::= { enterprises 248 }
hm2Root OBJECT IDENTIFIER ::= { hirschmann 11 }
END
"""


def obj(name, n, syntax="INTEGER { ok(1), fail(2) }", access="read-only", parent="hm2Root"):
    return f"""hm2{name} OBJECT-TYPE
    SYNTAX {syntax}
    MAX-ACCESS {access}
    STATUS current
    DESCRIPTION "description -- not a comment"
    ::= {{ {parent} {n} }}
"""


def fan(*objects):
    return ("HM2-FAN-MIB DEFINITIONS ::= BEGIN\nIMPORTS\n    hm2Root FROM HM2-TC-MIB;\n"
            + "\n".join(objects) + "\nEND\n")


def release(name, *objects, tc=TC):
    mc = mod("mib_catalog")
    ver, line = mc.release_version(name)
    return {"release": name, "version": ver, "line": line,
            "modules": {"HM2-TC-MIB.mib": tc, "HM2-FAN-MIB.mib": fan(*objects)}}


def standard_releases():
    return [
        release("hios_release_v07110", obj("Status", 1), obj("Gone", 2), obj("Gap", 4)),
        release("hios_release_p5_v08401", obj("Status", 1), obj("New", 3, "Unsigned32")),
        release("hios_release_p5_v10000",
                obj("Status", 1, "INTEGER { ok(1), fail(2), offline(3) }", "read-write"),
                obj("New", 3, "Unsigned32"), obj("Gap", 4)),
    ]


def make_zip(path, releases):
    with zipfile.ZipFile(path, "w") as z:
        for r in reversed(releases):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as t:
                for fn, text in r["modules"].items():
                    data = text.encode()
                    ti = tarfile.TarInfo("./" + fn)
                    ti.size = len(data)
                    t.addfile(ti, io.BytesIO(data))
            z.writestr("MIBs/" + r["release"] + ".tar.gz", buf.getvalue())
    return str(path)


def catalog():
    mc = mod("mib_catalog")
    return mc.build_catalog(standard_releases(), {})


OID = {n: f"1.3.6.1.4.1.248.11.{i}" for i, n in
       [(1, "hm2status"), (2, "hm2gone"), (3, "hm2new"), (4, "hm2gap")]}


def attr(oid):
    return {"syntax": "Unsigned32", "type": "integer", "access": "r",
            "sources": {"snmp": {"read": {"oid": oid, "method": "get"}}}}


class Emit:
    def __init__(self, tmp):
        self.tmp = tmp
        self.dir = tmp / "emit"
        self.dir.mkdir()
        self.cat = tmp / "cat.json"
        self.decl = tmp / "requires.yaml"
        self.decl.write_text("version: 1\nrequires: {}\n")
        attrs = {n: attr(o) for n, o in OID.items()}
        attrs["ifnumber"] = attr("1.3.6.1.2.1.2.1")
        attrs["ieeeobject"] = attr("1.0.8802.1.1.1.1")
        self.save(attrs)
        self.cat.write_text(json.dumps(catalog()))

    def save(self, attrs, path=None):
        doc = {"version": "2.6.0", "feature": "fan", "attributes": attrs}
        (path or self.dir / "fan.yaml").write_text(yaml.dump(doc, sort_keys=False))

    def attrs(self):
        return yaml.safe_load((self.dir / "fan.yaml").read_text())["attributes"]

    def declare(self, entries):
        self.decl.write_text(yaml.dump({"version": 1, "requires": entries}))

    def run(self, directory=None):
        return mod("wire_requires").annotate_dir(str(directory or self.dir), str(self.cat), str(self.decl))


@pytest.fixture
def emit(tmp_path, request):
    # Resolve the feature in the test body itself, so absence fails the test rather than setup.
    return tmp_path


def run_validator(tmp_path, monkeypatch, capsys, doc, scope=None):
    vs = mod("validate_schemas")
    schema = tmp_path / "vschemas"
    wire = tmp_path / "vwire"
    schema.mkdir(exist_ok=True)
    wire.mkdir(exist_ok=True)
    (wire / "fan.yaml").write_text(yaml.dump(doc, sort_keys=False))
    if scope is not None:
        (wire / "_scope.yaml").write_text(yaml.dump(scope, sort_keys=False))
    monkeypatch.setattr(vs, "SCHEMAS_DIR", str(schema))
    monkeypatch.setattr(vs, "WIRE_DIR", str(wire))
    monkeypatch.setattr(sys, "argv", ["validate_schemas.py", "--errors", "--json"])
    capsys.readouterr()
    with pytest.raises(SystemExit) as stop:
        vs.main()
    out = json.loads(capsys.readouterr().out)
    errors = [e for r in out.values() for e in r["errors"]]
    return stop.value.code, errors


def wire_with(req, where="attributes"):
    entry = attr(OID["hm2new"])
    if where == "methods":
        entry = {"type": "dict"}
    entry["requires"] = req
    return {"version": "2.6.0", "feature": "fan", where: {"hm2new": entry}}


# ---- releases ----------------------------------------------------------

def test_release_names():
    """Claim: prefixed and unprefixed HiOS archive names normalise to MM.m.PP."""
    mc = mod("mib_catalog")
    assert mc.release_version("hios_release_v07110") == ("07.1.10", None)
    assert mc.release_version("hios_release_p5_v08401") == ("08.4.01", "p5")
    assert mc.release_version("hios_release_v10400") == ("10.4.00", None)


def test_release_names_ifnt():
    """Claim: an unrecognised release archive name raises ValueError."""
    mc = mod("mib_catalog")
    for bad in ("hios_release_v1040", "hios_release_v10.4", "something_else"):
        with pytest.raises(ValueError, match="unrecognised release name"):
            mc.release_version(bad)


def test_release_order(tmp_path):
    """Claim: releases load in numeric version order regardless of archive-name order."""
    mc = mod("mib_catalog")
    z = make_zip(tmp_path / "MIBs.zip", standard_releases())
    rels, _ = mc.load_releases(z)
    assert [r["version"] for r in rels] == ["07.1.10", "08.4.01", "10.0.00"]
    assert mc.build_catalog(rels, {})["release_order"] == ["07.1.10", "08.4.01", "10.0.00"]


def test_release_order_ifnt(emit):
    """Claim: an out-of-order or malformed release sequence raises before a catalog is used."""
    mc = mod("mib_catalog")
    with pytest.raises(ValueError, match="strictly increasing"):
        mc.build_catalog(list(reversed(standard_releases())), {})
    with pytest.raises(ValueError, match="malformed release version"):
        mc.version_key("10.4")
    e = Emit(emit)
    c = json.loads(e.cat.read_text())
    c["release_order"] = list(reversed(c["release_order"]))
    e.cat.write_text(json.dumps(c))
    with pytest.raises(ValueError, match="strictly increasing"):
        e.run()


# ---- catalog -----------------------------------------------------------

def test_oid_resolution():
    """Claim: OIDs resolve across imported modules, including a module without IMPORTS."""
    mc = mod("mib_catalog")
    c = catalog()
    assert c["objects"]["hirschmann"]["oid"] == "1.3.6.1.4.1.248"
    assert c["objects"]["hm2Status"]["oid"] == "1.3.6.1.4.1.248.11.1"
    assert c["by_oid"]["1.3.6.1.4.1.248.11.3"] == ["hm2New"]
    assert c["unresolved_oids"] == []


def test_oid_resolution_ifnt():
    """Claim: an object whose parent cannot be resolved is flagged in unresolved_oids."""
    mc = mod("mib_catalog")
    c = mc.build_catalog([release("hios_release_v07110", obj("Lost", 9, parent="hm2Missing"))], {})
    assert c["unresolved_oids"] == ["hm2Lost"]


def test_mib_syntax():
    """Claim: OBJECT IDENTIFIER syntax is recorded and commented-out definitions are ignored."""
    mc = mod("mib_catalog")
    text = TC.replace("END\n", "-- hm2Commented OBJECT-TYPE\nEND\n")
    r = release("hios_release_v07110", obj("Id", 5, "OBJECT IDENTIFIER") +
                "-- hm2Commented OBJECT IDENTIFIER ::= { hm2Root 9 }\n")
    c = mc.build_catalog([r], {})
    assert c["objects"]["hm2Id"]["syntax"] == "OBJECT IDENTIFIER"
    assert c["objects"]["hm2Id"]["oid"] == "1.3.6.1.4.1.248.11.5"
    assert "hm2Commented" not in c["objects"]
    assert "hm2Commented" not in mc.parse_module("x", text).symbols


def test_mib_syntax_ifnt():
    """Claim: an object whose only parent definition is commented out is flagged as unresolved."""
    mc = mod("mib_catalog")
    tc = TC.replace("hm2Root OBJECT IDENTIFIER", "-- hm2Root OBJECT IDENTIFIER")
    c = mc.build_catalog([release("hios_release_v07110", obj("Id", 5, "OBJECT IDENTIFIER"), tc=tc)], {})
    assert "hm2Id" in c["unresolved_oids"]


def test_presence():
    """Claim: since, until and absent_between follow presence across releases."""
    o = catalog()["objects"]
    assert o["hm2New"]["since"] == "08.4.01" and "until" not in o["hm2New"]
    assert o["hm2Gone"]["since"] == "07.1.10" and o["hm2Gone"]["until"] == "07.1.10"
    assert o["hm2Gap"]["absent_between"] == ["08.4.01"]
    assert "absent_between" not in o["hm2Status"]


def test_presence_ifnt(emit):
    """Claim: a catalog entry whose until precedes its since raises instead of tagging wire."""
    e = Emit(emit)
    c = json.loads(e.cat.read_text())
    c["objects"]["hm2New"]["until"] = "07.1.10"
    e.cat.write_text(json.dumps(c))
    with pytest.raises(ValueError, match="min is later than max"):
        e.run()


def test_change_history():
    """Claim: syntax, access and enum-label changes are recorded at the release where they occur."""
    o = catalog()["objects"]
    changes = o["hm2Status"]["changes"]
    assert len(changes) == 1 and changes[0]["release"] == "10.0.00"
    changed = changes[0]["changed"]
    assert changed["access"] == {"from": "read-only", "to": "read-write"}
    assert changed["enums"]["to"]["offline"] == 3
    assert "syntax" in changed
    assert o["hm2Status"]["access"] == "read-write"
    assert "changes" not in o["hm2New"]


def test_change_history_ifnt():
    """Claim: an empty set of releases raises instead of producing a change history."""
    mc = mod("mib_catalog")
    with pytest.raises(ValueError, match="no MIB releases"):
        mc.build_catalog([], {})


def test_stamp_and_layout(tmp_path):
    """Claim: the catalog is stamped with script version and zip sha256, and layout uses hirschmann_hios/version."""
    mc = mod("mib_catalog")
    z = make_zip(tmp_path / "MIBs.zip", standard_releases())
    out = tmp_path / "cat.json"
    layout = tmp_path / "layout"
    assert mc.main(["--source", z, "--out", str(out), "--layout-dir", str(layout)]) == 0
    c = json.loads(out.read_text())
    assert c["source"]["mibs_zip_sha256"] == hashlib.sha256(open(z, "rb").read()).hexdigest()
    assert c["catalog_version"] == mc.CATALOG_VERSION
    assert (layout / "hirschmann_hios" / "08.4.01" / "HM2-FAN-MIB.mib").is_file()
    assert not (layout / "ietf").exists()


def test_stamp_and_layout_ifnt(tmp_path):
    """Claim: duplicate versions or a missing source stop the build without writing a catalog."""
    mc = mod("mib_catalog")
    rels = standard_releases()
    dup = copy.deepcopy(rels[0])
    dup["release"] = "hios_release_p5_v07110"
    z = make_zip(tmp_path / "dup.zip", rels + [dup])
    out = tmp_path / "cat.json"
    with pytest.raises(SystemExit, match="duplicate release versions"):
        mc.main(["--source", z, "--out", str(out)])
    with pytest.raises(SystemExit, match="source must be"):
        mc.main(["--source", str(tmp_path / "missing.zip"), "--out", str(out)])
    assert not out.exists()


# ---- emit --------------------------------------------------------------

def test_scope_and_outliers(emit):
    """Claim: emit writes pack scope once and tags only attributes that deviate from it."""
    e = Emit(emit)
    e.run()
    scope = yaml.safe_load((e.dir / "_scope.yaml").read_text())
    assert (scope["vendor"], scope["platform"]) == ("hirschmann", "hios")
    assert scope["sw_version"] == {"min": "07.1.10", "max": "10.0.00"}
    a = e.attrs()
    assert "requires" not in a["hm2status"]
    assert a["hm2new"]["requires"] == {"sw_version": {"min": "08.4.01"}}
    # hm2Gone is in the first release only; its max equals its min.
    assert a["hm2gone"]["requires"] == {"sw_version": {"max": "07.1.10"}}
    assert a["hm2gap"]["requires"] == {"sw_version": {"absent": ["08.4.01"]}}
    tagged = {n for n, v in a.items() if "requires" in v}
    assert tagged == {"hm2new", "hm2gone", "hm2gap"}


def test_scope_and_outliers_ifnt(emit):
    """Claim: a catalog with a malformed scope release raises and writes no scope file."""
    e = Emit(emit)
    c = json.loads(e.cat.read_text())
    c["release_order"][-1] = "latest"
    e.cat.write_text(json.dumps(c))
    with pytest.raises(ValueError, match="malformed release version"):
        e.run()
    assert not (e.dir / "_scope.yaml").exists()


def test_declared_requires(emit):
    """Claim: a declared sw_level and hw_type merge with the catalog sw_version at emit."""
    e = Emit(emit)
    e.declare({"fan.read_fan.hm2new": {"sw_level": "L3S", "hw_type": {"exclude": ["^EXAMPLE"]},
                                        "reason": "test", "evidence": "fixture"}})
    e.run()
    assert e.attrs()["hm2new"]["requires"] == {
        "sw_version": {"min": "08.4.01"}, "sw_level": "L3S", "hw_type": {"exclude": ["^EXAMPLE"]}}


def test_declared_requires_ifnt(emit):
    """Claim: a declared entry without evidence, with an unknown key, or matching no attribute raises."""
    e = Emit(emit)
    e.declare({"fan.hm2new": {"sw_level": "L3S", "reason": "test"}})
    with pytest.raises(SystemExit, match="needs reason: and evidence:"):
        e.run()
    e.declare({"fan.hm2new": {"sw_level": "L3S", "bogus": 1, "reason": "test", "evidence": "fixture"}})
    with pytest.raises(SystemExit, match="unknown keys"):
        e.run()
    e.declare({"fan.hm2new": {"sw_level": "L4X", "reason": "test", "evidence": "fixture"}})
    with pytest.raises(SystemExit, match="sw_level must be one of"):
        e.run()
    e.declare({"fan.hm2typo": {"sw_level": "L3S", "reason": "test", "evidence": "fixture"}})
    with pytest.raises(SystemExit, match="match no attribute"):
        e.run()


def test_outside_catalog(emit):
    """Claim: standard-MIB objects inherit the pack default and are counted as outside the catalog source."""
    e = Emit(emit)
    rep = e.run()
    a = e.attrs()
    assert "requires" not in a["ifnumber"] and "requires" not in a["ieeeobject"]
    assert rep["outside_catalog_source"] == 2
    assert rep["missing_hirschmann_mib_findings"] == []


def test_outside_catalog_ifnt(emit):
    """Claim: a Hirschmann object absent from the catalog is flagged as a missing-MIB finding."""
    e = Emit(emit)
    a = e.attrs()
    a["hm2unknown"] = attr("1.3.6.1.4.1.248.11.200.1")
    e.save(a)
    rep = e.run()
    assert rep["missing_hirschmann_mib_findings"] == [
        {"file": "fan.yaml", "attr": "hm2unknown", "oid": "1.3.6.1.4.1.248.11.200.1"}]
    assert rep["outside_catalog_source"] == 2


def test_emit_only(emit):
    """Claim: annotation writes scope and requirements into the temporary emit directory."""
    e = Emit(emit)
    e.run()
    assert (e.dir / "_scope.yaml").is_file()
    assert "requires" in e.attrs()["hm2new"]
    assert sorted(p.name for p in e.dir.iterdir()) == ["_scope.yaml", "fan.yaml"]


def test_emit_only_ifnt(emit):
    """Claim: annotation refuses a crude_engine/wire path and leaves it unchanged."""
    e = Emit(emit)
    live = emit / "crude_engine" / "wire"
    live.mkdir(parents=True)
    e.save(e.attrs(), live / "fan.yaml")
    before = (live / "fan.yaml").read_bytes()
    with pytest.raises(SystemExit, match="refuses to write live"):
        e.run(live)
    assert (live / "fan.yaml").read_bytes() == before
    assert not (live / "_scope.yaml").exists()


def test_generator_catalog(emit, monkeypatch):
    """Claim: the isolated generator annotates its output when --catalog is given."""
    e = Emit(emit)
    bg = mod("batch_generate_MIB")
    for k in ("xml_schema_path", "overrides_path", "master_schema_path", "output_dir"):
        monkeypatch.setattr(bg, k, getattr(bg, k))
    monkeypatch.setattr(bg, "process_captured_pages", lambda: None)
    with contextlib.redirect_stdout(io.StringIO()):
        bg._cli(["--isolated", "--outdir", str(e.dir), "--catalog", str(e.cat),
                 "--requires-input", str(e.decl)])
    assert (e.dir / "_scope.yaml").is_file()
    assert e.attrs()["hm2new"]["requires"] == {"sw_version": {"min": "08.4.01"}}


def test_generator_catalog_ifnt(emit, monkeypatch):
    """Claim: the isolated generator raises when --catalog names a catalog with reversed releases."""
    e = Emit(emit)
    bg = mod("batch_generate_MIB")
    for k in ("xml_schema_path", "overrides_path", "master_schema_path", "output_dir"):
        monkeypatch.setattr(bg, k, getattr(bg, k))
    monkeypatch.setattr(bg, "process_captured_pages", lambda: None)
    c = json.loads(e.cat.read_text())
    c["release_order"].reverse()
    e.cat.write_text(json.dumps(c))
    with pytest.raises(ValueError, match="strictly increasing"):
        bg._cli(["--isolated", "--outdir", str(e.dir), "--catalog", str(e.cat),
                 "--requires-input", str(e.decl)])


# ---- validator ---------------------------------------------------------

def test_validator_keys(emit, monkeypatch, capsys):
    """Claim: validate_schemas accepts a valid requires block on a wire attribute and method."""
    mod("wire_requires")
    for where in ("attributes", "methods"):
        code, errors = run_validator(emit, monkeypatch, capsys, wire_with(
            {"sw_version": {"min": "08.4.01", "max": "10.3.04", "absent": ["09.0.04"]},
             "sw_level": "L3S", "hw_type": {"exclude": ["^EXAMPLE"]}}, where))
        assert (code, errors) == (0, [])
    # The same validator must distinguish the valid block from an invalid one.
    code, errors = run_validator(emit, monkeypatch, capsys, wire_with({"vendor": "hirschmann"}))
    assert code == 1 and any("unknown requires keys" in e for e in errors)


def test_validator_keys_ifnt(emit, monkeypatch, capsys):
    """Claim: validate_schemas reports an unknown requires key on an attribute or method as a structural error."""
    for where in ("attributes", "methods"):
        code, errors = run_validator(emit, monkeypatch, capsys, wire_with({"platform": "hios"}, where))
        assert code == 1
        assert any("unknown requires keys" in e and where in e for e in errors)


def test_validator_versions(emit, monkeypatch, capsys):
    """Claim: validate_schemas accepts an ordered sw_version range containing its absent releases."""
    mod("wire_requires")
    code, errors = run_validator(emit, monkeypatch, capsys, wire_with(
        {"sw_version": {"min": "09.0.04", "max": "10.3.04", "absent": ["09.4.03"]}}))
    assert (code, errors) == (0, [])


def test_validator_versions_ifnt(emit, monkeypatch, capsys):
    """Claim: validate_schemas flags a malformed, reversed or out-of-range sw_version."""
    cases = [
        ({"min": "9.0"}, "is not a release version"),
        ({"min": "10.3.04", "max": "09.0.04"}, "min is later than max"),
        ({"min": "09.0.04", "absent": ["08.4.01"]}, "outside the version range"),
        ({"from": "09.0.04"}, "unknown requires.sw_version keys"),
    ]
    for sw, message in cases:
        code, errors = run_validator(emit, monkeypatch, capsys, wire_with({"sw_version": sw}))
        assert code == 1, sw
        assert any(message in e for e in errors), (sw, errors)


def test_validator_levels(emit, monkeypatch, capsys):
    """Claim: validate_schemas accepts every software level from L2S to L3A."""
    wr = mod("wire_requires")
    assert wr.SW_LEVELS == ["L2S", "L2E", "L2A", "L3S", "L3A"]
    for level in ("L2S", "L2E", "L2A", "L3S", "L3A"):
        code, errors = run_validator(emit, monkeypatch, capsys, wire_with({"sw_level": level}))
        assert (code, errors) == (0, [])


def test_validator_levels_ifnt(emit, monkeypatch, capsys):
    """Claim: validate_schemas flags a software level outside L2S, L2E, L2A, L3S, L3A."""
    code, errors = run_validator(emit, monkeypatch, capsys, wire_with({"sw_level": "L2X"}))
    assert code == 1
    assert any("requires.sw_level must be one of" in e for e in errors)


def test_validator_hardware(emit, monkeypatch, capsys):
    """Claim: validate_schemas accepts hw_type exclusions written as regular expressions."""
    wr = mod("wire_requires")
    assert wr.check_requires({"hw_type": {"exclude": ["^EXAMPLE"]}}) == []
    code, errors = run_validator(emit, monkeypatch, capsys,
                                 wire_with({"hw_type": {"exclude": ["^EXAMPLE", "OTHER$"]}}))
    assert (code, errors) == (0, [])


def test_validator_hardware_ifnt(emit, monkeypatch, capsys):
    """Claim: validate_schemas flags malformed hardware exclusions and invalid regular expressions."""
    for hw, message in (({"include": ["X"]}, "must be {exclude"),
                        ({"exclude": ["["]}, "invalid regex")):
        code, errors = run_validator(emit, monkeypatch, capsys, wire_with({"hw_type": hw}))
        assert code == 1
        assert any(message in e for e in errors)


def test_validator_scope(emit, monkeypatch, capsys):
    """Claim: validate_schemas accepts the pack scope file written by the annotator."""
    e = Emit(emit)
    e.run()
    scope = yaml.safe_load((e.dir / "_scope.yaml").read_text())
    doc = yaml.safe_load((e.dir / "fan.yaml").read_text())
    assert run_validator(emit, monkeypatch, capsys, doc, scope) == (0, [])


def test_validator_scope_ifnt(emit, monkeypatch, capsys):
    """Claim: validate_schemas flags a pack scope whose minimum release is later than its maximum."""
    scope = {"vendor": "hirschmann", "platform": "hios",
             "sw_version": {"min": "10.4.00", "max": "07.1.10"}}
    code, errors = run_validator(emit, monkeypatch, capsys,
                                 {"version": "2.6.0", "feature": "fan", "attributes": {}}, scope)
    assert code == 1
    assert any("min is later than max" in e for e in errors)
