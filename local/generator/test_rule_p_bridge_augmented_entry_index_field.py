"""Unit tests for p_bridge_augmented_entry_index_field. Offline TEMP emits only."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
GENERATOR = os.path.join(HERE, "batch_generate_MIB.py")


def obj(mib, oid, parent, name, syntax="Integer32", index=None, augments=None, access="not accessible"):
    attrs = dict(OID=str(oid), Parent=parent, name=name, access=access, status="current")
    if augments:
        attrs["augments"] = augments
    o = ET.SubElement(mib, "ObjectType", attrs)
    ET.SubElement(o, "Syntax", name=syntax)
    if index:
        idx = ET.SubElement(o, "Index")
        for i in index:
            ET.SubElement(idx, "Value", name=i)


def build():
    root = ET.Element("MIB-CONTAINER")
    container = ET.SubElement(root, "MIB")
    bridge = ET.SubElement(container, "Definition", name="BRIDGE-MIB")
    ET.SubElement(bridge, "ObjectIdentifier", OID="1.3.6.1.2.1.17", Parent="", name="bridgeRoot")
    obj(bridge, 1, "bridgeRoot", "dot1dBasePortEntry", "Dot1dBasePortEntry", index=["dot1dBasePort"])
    obj(bridge, 1, "dot1dBasePortEntry", "dot1dBasePort", access="read only")
    p = ET.SubElement(container, "Definition", name="P-BRIDGE-MIB")
    ET.SubElement(p, "ObjectIdentifier", OID="1.3.6.1.2.1.17.6", Parent="", name="pBridgeRoot")
    obj(p, 1, "pBridgeRoot", "dot1dPortGarpTable", "SEQUENCE OF Dot1dPortGarpEntry")
    obj(p, 1, "dot1dPortGarpTable", "dot1dPortGarpEntry", "Dot1dPortGarpEntry", augments="dot1dBasePortEntry")
    obj(p, 1, "dot1dPortGarpEntry", "dot1dPortGarpJoinTime", access="read write")
    obj(p, 2, "pBridgeRoot", "dot1dTpHCPortTable", "SEQUENCE OF Dot1dTpHCPortEntry")
    obj(p, 1, "dot1dTpHCPortTable", "dot1dTpHCPortEntry", "Dot1dTpHCPortEntry", index=["dot1dTpPort"])
    obj(p, 3, "pBridgeRoot", "dot1dTrafficClassTable", "SEQUENCE OF Dot1dTrafficClassEntry")
    obj(p, 1, "dot1dTrafficClassTable", "dot1dTrafficClassEntry", "Dot1dTrafficClassEntry",
        index=["dot1dBasePort", "dot1dTrafficClassPriority"])
    ET.SubElement(p, "ObjectIdentifier", OID="4", Parent="pBridgeRoot", name="dot1dPriority")
    obj(p, 4, "pBridgeRoot", "dot1dPbridgeScalar", access="read only")
    return root


def require_generator_success(process):
    """Raise the diagnostic emitted by a generator process that failed."""
    if process.returncode:
        raise ValueError(process.stderr.strip())


class TestPBridgeContainerIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="pbridge-test-") as tmp:
            xml = os.path.join(tmp, "mib.xml")
            ET.ElementTree(build()).write(xml, encoding="utf-8")
            out = os.path.join(tmp, "out")
            subprocess.run([sys.executable, GENERATOR, "--isolated", "--outdir", out, "--xml", xml,
                            "--overrides", os.path.join(tmp, "none.yaml"),
                            "--master", os.path.join(tmp, "none.md")],
                           check=True, capture_output=True, text=True)
            with open(os.path.join(out, "p-bridge.yaml"), encoding="utf-8") as f:
                cls.attrs = yaml.safe_load(f)["attributes"]
            with open(os.path.join(out, "bridge.yaml"), encoding="utf-8") as f:
                cls.other = yaml.safe_load(f)["attributes"]

    def mops(self, name):
        return self.attrs[name]["sources"]["mops"]["read"]

    def test_augmented_entry_and_table_inherit_index(self):
        """A P-BRIDGE-MIB augmented entry and its table emit the index inherited through AUGMENTS."""
        for name in ("dot1dportgarpentry", "dot1dportgarptable"):
            self.assertEqual(self.mops(name)["index_field"], "dot1dBasePort")

    def test_declared_index_is_not_replaced_by_base_port(self):
        """P-BRIDGE-MIB dot1dTpHCPort table and entry emit their declared dot1dTpPort index."""
        for name in ("dot1dtphcportentry", "dot1dtphcporttable"):
            self.assertEqual(self.mops(name)["index_field"], "dot1dTpPort")

    def test_compound_index_preserves_mib_order(self):
        """A P-BRIDGE-MIB table and entry emit a compound index in the order declared by the MIB."""
        for name in ("dot1dtrafficclassentry", "dot1dtrafficclasstable"):
            self.assertEqual(self.mops(name)["index_fields"], ["dot1dBasePort", "dot1dTrafficClassPriority"])


    def test_ifnt_augmented_entry_resolves_signals_error(self):
        """If a P-BRIDGE-MIB entry augments an unknown entry, generation stops and signals the unresolved AUGMENTS."""
        root = build()
        for o in root.iter("ObjectType"):
            if o.get("name") == "dot1dPortGarpEntry":
                o.set("augments", "missingEntry")
        with tempfile.TemporaryDirectory(prefix="pbridge-negative-") as tmp:
            xml = os.path.join(tmp, "mib.xml")
            ET.ElementTree(root).write(xml, encoding="utf-8")
            p = subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", os.path.join(tmp, "out"),
                 "--xml", xml, "--overrides", os.path.join(tmp, "none.yaml"),
                 "--master", os.path.join(tmp, "none.md")],
                capture_output=True, text=True)
        with self.assertRaisesRegex(ValueError, re.escape("P-BRIDGE-MIB dot1dPortGarpEntry cannot resolve AUGMENTS missingEntry")):
            require_generator_success(p)

if __name__ == "__main__":
    unittest.main()
