#!/usr/bin/env python3
"""Tests for the HiOS MIB release catalog and requires: emit annotation."""
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)

import mib_catalog  # noqa: E402
import wire_requires  # noqa: E402

FAN_TMPL = """
HM2-FAN-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE, Unsigned32 FROM SNMPv2-SMI
    hm2ConfigurationMibs FROM HM2-TC-MIB;
hm2ConfigurationMibs OBJECT IDENTIFIER ::= {{ enterprises 248 }} -- placeholder, replaced below
{extra_oid}
hm2FanStatus OBJECT-TYPE
    SYNTAX {syntax}
    MAX-ACCESS {access}
    STATUS current
    DESCRIPTION "fan status"
    ::= {{ hm2ConfigurationMibs 1 }}
{extra_obj}
END
"""

TC = """
HM2-TC-MIB DEFINITIONS ::= BEGIN
hirschmann OBJECT IDENTIFIER ::= { enterprises 248 }
hm2ConfigurationMibs OBJECT IDENTIFIER ::= { hirschmann 11 }
END
"""


def fan(syntax="INTEGER { ok(1), fail(2) }", access="read-only", extra_obj="", extra_oid=""):
    text = FAN_TMPL.format(syntax=syntax, access=access, extra_obj=extra_obj, extra_oid=extra_oid)
    return text.replace("hm2ConfigurationMibs OBJECT IDENTIFIER ::= { enterprises 248 } -- placeholder, replaced below\n", "")


NEW_OBJ = """
hm2FanSpeed OBJECT-TYPE
    SYNTAX Unsigned32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "speed"
    ::= { hm2ConfigurationMibs 2 }
"""


def make_zip(path, releases):
    """releases: {dirname: {file: text}}"""
    with zipfile.ZipFile(path, "w") as z:
        for rel, files in releases.items():
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as t:
                for fn, text in files.items():
                    data = text.encode()
                    ti = tarfile.TarInfo(f"./{fn}")
                    ti.size = len(data)
                    t.addfile(ti, io.BytesIO(data))
            z.writestr(f"MIBs/{rel}.tar.gz", buf.getvalue())


class VersionTests(unittest.TestCase):
    def test_normalise(self):
        self.assertEqual(mib_catalog.release_version("hios_release_v07110"), ("07.1.10", None))
        self.assertEqual(mib_catalog.release_version("hios_release_p5_v08401"), ("08.4.01", "p5"))
        self.assertEqual(mib_catalog.release_version("hios_release_v10400"), ("10.4.00", None))
        self.assertEqual(mib_catalog.release_version("hios_release_p5_v10304"), ("10.3.04", "p5"))

    def test_ordering(self):
        vs = ["10.4.00", "08.4.01", "07.1.10", "10.3.04", "09.0.04"]
        self.assertEqual(sorted(vs, key=mib_catalog.version_key),
                         ["07.1.10", "08.4.01", "09.0.04", "10.3.04", "10.4.00"])

    def test_bad_name(self):
        with self.assertRaises(ValueError):
            mib_catalog.release_version("something_else")


class CatalogFixtureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.zip = os.path.join(self.tmp.name, "MIBs.zip")
        make_zip(self.zip, {
            # deliberately out of name order: v07110 sorts after p5_* by name
            "hios_release_p5_v08401": {"HM2-TC-MIB.mib": TC, "HM2-FAN-MIB.mib": fan(extra_obj=NEW_OBJ)},
            "hios_release_v07110": {"HM2-TC-MIB.mib": TC, "HM2-FAN-MIB.mib": fan()},
            "hios_release_p5_v09004": {"HM2-TC-MIB.mib": TC, "HM2-FAN-MIB.mib": fan(
                syntax="INTEGER { ok(1), fail(2), absent(3) }", access="read-write")},
        })

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_and_since_until(self):
        rels, info = mib_catalog.load_releases(self.zip)
        self.assertEqual([r["version"] for r in rels], ["07.1.10", "08.4.01", "09.0.04"])
        cat = mib_catalog.build_catalog(rels, info)
        fan_status = cat["objects"]["hm2FanStatus"]
        self.assertEqual(fan_status["since"], "07.1.10")
        self.assertNotIn("until", fan_status)
        self.assertEqual(fan_status["oid"], "1.3.6.1.4.1.248.11.1")
        speed = cat["objects"]["hm2FanSpeed"]
        self.assertEqual(speed["since"], "08.4.01")
        changes = fan_status["changes"]
        self.assertEqual(changes[0]["release"], "09.0.04")
        self.assertIn("syntax", changes[0]["changed"])
        self.assertEqual(changes[0]["changed"]["access"], {"from": "read-only", "to": "read-write"})
        self.assertEqual(changes[0]["changed"]["enums"]["to"].get("absent"), 3)
        self.assertEqual(cat["by_oid"]["1.3.6.1.4.1.248.11.2"], ["hm2FanSpeed"])

    def test_until_when_dropped(self):
        z = os.path.join(self.tmp.name, "drop.zip")
        make_zip(z, {
            "hios_release_v07110": {"HM2-TC-MIB.mib": TC, "HM2-FAN-MIB.mib": fan(extra_obj=NEW_OBJ)},
            "hios_release_p5_v08401": {"HM2-TC-MIB.mib": TC, "HM2-FAN-MIB.mib": fan()},
        })
        rels, info = mib_catalog.load_releases(z)
        cat = mib_catalog.build_catalog(rels, info)
        self.assertEqual(cat["objects"]["hm2FanSpeed"]["until"], "07.1.10")

    def test_cli_stamps_zip_hash(self):
        out = os.path.join(self.tmp.name, "cat.json")
        rc = mib_catalog.main(["--source", self.zip, "--out", out])
        self.assertEqual(rc, 0)
        cat = json.load(open(out))
        self.assertEqual(cat["source"]["mibs_zip_sha256"], mib_catalog.sha256_file(self.zip))
        self.assertEqual(cat["catalog_version"], mib_catalog.CATALOG_VERSION)

    def test_comment_and_syntax_object_identifier(self):
        text = """
X-MIB DEFINITIONS ::= BEGIN
hm2Root OBJECT IDENTIFIER ::= { enterprises 248 }
-- hm2Gone OBJECT IDENTIFIER ::= { hm2Root 9 }
hm2Id OBJECT-TYPE
    SYNTAX OBJECT IDENTIFIER
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "id"
    ::= { hm2Root 1 }
END
"""
        m = mib_catalog.parse_module("X-MIB", text)
        self.assertIn("hm2Id", m.symbols)
        self.assertNotIn("hm2Gone", m.symbols)
        self.assertEqual(m.symbols["hm2Id"]["syntax"], "OBJECT IDENTIFIER")


FIXTURE_CATALOG = {
    "catalog_version": "test",
    "vendor": "hirschmann",
    "platform": "hios",
    "source": {"mibs_zip_sha256": "0" * 64},
    "release_order": ["07.1.10", "08.4.01", "09.0.04"],
    "objects": {
        "hm2Old": {"since": "07.1.10", "oid": "1.3.6.1.4.1.248.11.1.1"},
        "hm2New": {"since": "08.4.01", "oid": "1.3.6.1.4.1.248.11.1.2"},
        "hm2Gone": {"since": "07.1.10", "until": "08.4.01", "oid": "1.3.6.1.4.1.248.11.1.3"},
        "hm2Gap": {"since": "07.1.10", "absent_between": ["08.4.01"], "oid": "1.3.6.1.4.1.248.11.1.4"},
    },
    "by_oid": {
        "1.3.6.1.4.1.248.11.1.1": ["hm2Old"],
        "1.3.6.1.4.1.248.11.1.2": ["hm2New"],
        "1.3.6.1.4.1.248.11.1.3": ["hm2Gone"],
        "1.3.6.1.4.1.248.11.1.4": ["hm2Gap"],
    },
}


def write_emit(d):
    doc = {
        "version": "2.6.0",
        "feature": "fan",
        "attributes": {
            name.lower(): {
                "syntax": "Unsigned32", "type": "integer", "access": "r",
                "sources": {"snmp": {"read": {"oid": oid, "method": "get"}}},
            }
            for oid, names in FIXTURE_CATALOG["by_oid"].items() for name in names
        },
    }
    doc["attributes"]["ifnumber"] = {
        "syntax": "Integer32", "type": "integer", "access": "r",
        "sources": {"snmp": {"read": {"oid": "1.3.6.1.2.1.2.1", "method": "get"}}},
    }
    import yaml
    with open(os.path.join(d, "fan.yaml"), "w") as f:
        yaml.dump(doc, f, sort_keys=False)


class RequiresEmitTests(unittest.TestCase):
    def setUp(self):
        import yaml
        self.yaml = yaml
        self.tmp = tempfile.TemporaryDirectory()
        self.emit = os.path.join(self.tmp.name, "emit")
        os.makedirs(self.emit)
        write_emit(self.emit)
        self.cat = os.path.join(self.tmp.name, "cat.json")
        json.dump(FIXTURE_CATALOG, open(self.cat, "w"))
        self.empty = os.path.join(self.tmp.name, "requires.yaml")
        open(self.empty, "w").write("version: 1\nrequires: {}\n")

    def tearDown(self):
        self.tmp.cleanup()

    def attrs(self):
        return self.yaml.safe_load(open(os.path.join(self.emit, "fan.yaml")))["attributes"]

    def test_scope_once_and_only_outliers_tagged(self):
        rep = wire_requires.annotate_dir(self.emit, self.cat, self.empty)
        scope = self.yaml.safe_load(open(os.path.join(self.emit, "_scope.yaml")))
        self.assertEqual(scope["platform"], "hios")
        self.assertEqual(scope["sw_version"], {"min": "07.1.10", "max": "09.0.04"})
        a = self.attrs()
        self.assertNotIn("requires", a["hm2old"])
        self.assertNotIn("requires", a["ifnumber"])
        self.assertEqual(a["hm2new"]["requires"], {"sw_version": {"min": "08.4.01"}})
        self.assertEqual(a["hm2gone"]["requires"], {"sw_version": {"max": "08.4.01"}})
        self.assertEqual(a["hm2gap"]["requires"], {"sw_version": {"absent": ["08.4.01"]}})
        self.assertEqual(rep["tagged_later_since"], 1)
        self.assertEqual(rep["tagged_until"], 1)
        self.assertEqual(rep["not_in_catalog"], 1)
        self.assertEqual(rep["not_in_catalog_by_class"], {"ietf_standard": 1})

    def test_declared_sw_level_lands_in_emit(self):
        decl = os.path.join(self.tmp.name, "decl.yaml")
        open(decl, "w").write(
            "version: 1\nrequires:\n  fan.hm2old:\n    sw_level: L3S\n"
            "    hw_type: {exclude: ['^EXAMPLE']}\n    reason: test\n    evidence: fixture\n"
        )
        rep = wire_requires.annotate_dir(self.emit, self.cat, decl)
        self.assertEqual(self.attrs()["hm2old"]["requires"],
                         {"sw_level": "L3S", "hw_type": {"exclude": ["^EXAMPLE"]}})
        self.assertEqual(rep["declared_tagged"], 1)

    def test_declared_entry_needs_reason_and_evidence(self):
        decl = os.path.join(self.tmp.name, "bad.yaml")
        open(decl, "w").write("requires:\n  fan.hm2old:\n    sw_level: L3S\n")
        with self.assertRaises(SystemExit):
            wire_requires.load_declared(decl)

    def test_shipped_requires_input_is_empty(self):
        self.assertEqual(wire_requires.load_declared(wire_requires.DEFAULT_REQUIRES), {})

    def test_refuses_live_wire(self):
        with self.assertRaises(SystemExit):
            wire_requires.annotate_dir(os.path.join(ROOT, "crude_engine", "wire"), self.cat, self.empty)

    def test_validator_accepts_requires_key(self):
        # The requires: key lives on wire attributes. validate_schemas.py checks
        # schema keys and only looks wire attributes up by name, so an annotated
        # wire must not add structural errors. Validate a copy of the tree whose
        # wire carries requires: and _scope.yaml.
        import shutil
        wire_requires.annotate_dir(self.emit, self.cat, self.empty)
        self.assertIn("requires", self.attrs()["hm2new"])
        tree = os.path.join(self.tmp.name, "tree")
        shutil.copytree(os.path.join(ROOT, "crude_engine"), os.path.join(tree, "crude_engine"))
        shutil.copytree(HERE, os.path.join(tree, "local", "generator"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        vs = os.path.join(tree, "local", "generator", "validate_schemas.py")
        base = subprocess.run([sys.executable, vs, "--errors"], cwd=tree, capture_output=True, text=True)
        wdir = os.path.join(tree, "crude_engine", "wire")
        shutil.copy(os.path.join(self.emit, "fan.yaml"), os.path.join(wdir, "fan.yaml"))
        shutil.copy(os.path.join(self.emit, "_scope.yaml"), os.path.join(wdir, "_scope.yaml"))
        after = subprocess.run([sys.executable, vs, "--errors"], cwd=tree, capture_output=True, text=True)
        self.assertEqual(after.returncode, base.returncode, after.stdout + after.stderr)
        self.assertEqual(after.stdout, base.stdout)
        self.assertIn("0 errors", after.stdout)


if __name__ == "__main__":
    unittest.main()
