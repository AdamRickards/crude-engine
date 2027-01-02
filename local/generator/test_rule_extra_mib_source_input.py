"""Unit tests for extra_mib_source_input. Offline TEMP emits only."""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))


def primary_xml():
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    defs = {}
    for name in ("SNMPv2-SMI", "SNMPv2-TC", "IF-MIB", "LAG-MIB", "RFC1213-MIB"):
        defs[name] = ET.SubElement(mib, "Definition", name=name)
    ET.SubElement(defs["SNMPv2-SMI"], "ObjectIdentifier", name="mib-2", OID="1.3.6.1.2.1", Parent="")
    ET.SubElement(defs["SNMPv2-SMI"], "ObjectIdentifier", name="transmission", OID="10", Parent="mib-2")
    tc = ET.SubElement(defs["SNMPv2-TC"], "TextualConvention", name="TruthValue")
    ET.SubElement(tc, "Syntax", name="INTEGER")
    tc = ET.SubElement(defs["IF-MIB"], "TextualConvention", name="InterfaceIndex")
    ET.SubElement(tc, "Syntax", name="Integer32")

    def obj(module, name, oid, parent, syntax):
        o = ET.SubElement(defs[module], "ObjectType", name=name, OID=oid, Parent=parent, access="read only")
        ET.SubElement(o, "Syntax", name=syntax)

    obj("IF-MIB", "ifIndex", "1.3.6.1.2.1.2.2.1.1", "", "InterfaceIndex")
    # Same descriptor, different identifier: primary vendor data must survive.
    ET.SubElement(defs["LAG-MIB"], "ObjectIdentifier", name="dot3", OID="1.3.6.1.4.1.999", Parent="")
    obj("LAG-MIB", "lagChild", "1", "dot3", "Integer32")
    obj("RFC1213-MIB", "atNetAddress", "1.3.6.1.2.1.3.1.1.3", "", "NetworkAddress")
    return root


def require_generator_success(process):
    """Raise the diagnostic emitted by a generator process that failed."""
    if process.returncode:
        raise ValueError(process.stderr.strip())


class TestExtraMibSourceInput(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="extra-mib-test-")
        self.addCleanup(self.tmp.cleanup)
        base = self.tmp.name
        self.gen = os.path.join(base, "local", "generator")
        os.makedirs(self.gen)
        for name in ("batch_generate_MIB.py", "extra_mib_sources.py"):
            src = os.path.join(HERE, name)
            if os.path.isfile(src):
                shutil.copy2(src, os.path.join(self.gen, name))
        self.inputs = os.path.join(self.gen, "inputs", "ietf")
        shutil.copytree(os.path.join(HERE, "inputs", "ietf"), self.inputs)
        xml = os.path.join(base, "local", "reference", "MOPS", "mops_hios.xml")
        os.makedirs(os.path.dirname(xml))
        ET.ElementTree(primary_xml()).write(xml, encoding="utf-8")
        self.out = os.path.join(base, "out")

    def run_emit(self):
        return subprocess.run(
            [sys.executable, os.path.join(self.gen, "batch_generate_MIB.py"), "--isolated",
             "--outdir", self.out, "--overrides", os.path.join(self.tmp.name, "none.yaml"),
             "--master", os.path.join(self.tmp.name, "none.md")],
            capture_output=True, text=True,
        )

    def load(self, feature):
        path = os.path.join(self.out, feature + ".yaml")
        self.assertTrue(os.path.isfile(path), f"generator did not emit {feature}.yaml")
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f)

    def test_emits_declared_etherlike_objects(self):
        """The declared EtherLike-MIB emits its 45 objects as SNMP sources with MIB-derived OIDs and access."""
        p = self.run_emit()
        self.assertEqual(p.returncode, 0, p.stderr)
        attrs = self.load("etherlike")["attributes"]
        self.assertEqual(len(attrs), 45)
        self.assertEqual(attrs["dot3statslatecollisions"], {
            "syntax": "Counter32", "type": "integer", "access": "r",
            "sources": {"snmp": {"read": {"oid": "1.3.6.1.2.1.10.7.2.1.8", "method": "walk"}}},
        })
        self.assertNotIn("ifindex", attrs)
        self.assertTrue(all(set(a["sources"]) == {"snmp"} for a in attrs.values()))

    def test_stamps_source_provenance(self):
        """Every sourced IETF MIB used by an emitted feature is stamped with its file SHA-256, RFC and source URL."""
        p = self.run_emit()
        self.assertEqual(p.returncode, 0, p.stderr)
        seen = set()
        for feature, expected in (
            ("etherlike", {"EtherLike-MIB", "SNMPv2-CONF"}),
            ("rfc1213", {"RFC1155-SMI"}),
        ):
            stamps = (self.load(feature).get("meta") or {}).get("mib_sources", [])
            self.assertEqual({s["mib"] for s in stamps}, expected)
            for s in stamps:
                folder = os.path.join(self.inputs, s["mib"])
                with open(os.path.join(folder, s["mib"] + ".mib"), "rb") as f:
                    digest = hashlib.sha256(f.read()).hexdigest()
                with open(os.path.join(folder, "provenance.json"), encoding="utf-8") as f:
                    prov = json.load(f)
                self.assertEqual(s["source_sha256"], digest)
                self.assertEqual((s["rfc"], s["url"]), (prov["rfc"], prov["url"]))
                seen.add(s["mib"])
        self.assertEqual(seen, {os.path.basename(p) for p in glob.glob(os.path.join(self.inputs, "*"))})

    def test_preserves_primary_identifier_on_collision(self):
        """An EtherLike descriptor shared with LAG-MIB resolves to each module's own OID without changing the primary object."""
        p = self.run_emit()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(
            self.load("etherlike")["attributes"]["dot3statstable"]["sources"]["snmp"]["read"]["oid"],
            "1.3.6.1.2.1.10.7.2",
        )
        lag = self.load("lag")
        self.assertEqual(lag["attributes"]["lagchild"]["sources"]["snmp"]["read"]["oid"], "1.3.6.1.4.1.999.1")
        self.assertNotIn("meta", lag)

    def test_ifnt_hash_matches_signals_error(self):
        """If an IETF MIB differs from its provenance SHA-256, generation stops and signals a sha256 mismatch."""
        with open(os.path.join(self.inputs, "EtherLike-MIB", "EtherLike-MIB.mib"), "a", encoding="utf-8") as f:
            f.write("-- changed after provenance was recorded\n")
        p = self.run_emit()
        with self.assertRaisesRegex(ValueError, re.escape("EtherLike-MIB: sha256 mismatch")):
            require_generator_success(p)

    def test_ifnt_import_exists_signals_error(self):
        """If an imported IETF module is absent, generation stops and names the missing imported module."""
        shutil.rmtree(os.path.join(self.inputs, "SNMPv2-CONF"))
        p = self.run_emit()
        with self.assertRaisesRegex(ValueError, re.escape("missing imported module SNMPv2-CONF")):
            require_generator_success(p)

    def test_ifnt_primary_object_is_overwritten_signals_error(self):
        """If an IETF MIB redefines a primary object, generation stops and signals a conflict instead of overwriting it."""
        folder = os.path.join(self.inputs, "EtherLike-MIB")
        path = os.path.join(folder, "EtherLike-MIB.mib")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        text = text.replace("dot3StatsLateCollisions", "lagChild")
        data = text.encode()
        with open(path, "wb") as f:
            f.write(data)
        pp = os.path.join(folder, "provenance.json")
        with open(pp, encoding="utf-8") as f:
            prov = json.load(f)
        prov["sha256"] = hashlib.sha256(data).hexdigest()
        with open(pp, "w", encoding="utf-8") as f:
            json.dump(prov, f)
        p = self.run_emit()
        with self.assertRaisesRegex(ValueError, re.escape("lagChild conflicts with an existing MIB definition")):
            require_generator_success(p)


if __name__ == "__main__":
    unittest.main()
