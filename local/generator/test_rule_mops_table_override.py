"""Unit tests for generator rule: mops_table_override_declared (#80/#243).

Runs offline using synthetic MIB XML + local/generator/overrides.yaml into a TEMP dir.
Never writes crude_engine/wire.
"""
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
GENERATOR = os.path.join(HERE, "batch_generate_MIB.py")
OVERRIDES = os.path.join(HERE, "overrides.yaml")


def _build_xml():
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="Q-BRIDGE-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.2.1.17.7.1.4.2", Parent="", name="dot1qVlanCurrentTable")
    e = ET.SubElement(d, "ObjectType", OID="1", Parent="dot1qVlanCurrentTable", access="not accessible", name="dot1qVlanCurrentEntry", status="current")
    ET.SubElement(e, "Syntax", name="Dot1qVlanCurrentEntry")
    idx = ET.SubElement(e, "Index")
    ET.SubElement(idx, "Value", name="dot1qVlanTimeMark")
    ET.SubElement(idx, "Value", name="dot1qVlanIndex")
    o = ET.SubElement(d, "ObjectType", OID="2", Parent="dot1qVlanCurrentEntry", access="not accessible", name="dot1qVlanIndex", status="current")
    ET.SubElement(o, "Syntax", name="VlanIndex")
    return root


class TestMopsTableOverrideDeclared(unittest.TestCase):
    def test_dot1qvlanindex_reads_dot1qVlanStaticEntry(self):
        with tempfile.TemporaryDirectory(prefix="mops-tbl-test-") as tmp:
            xml_path = os.path.join(tmp, "mib.xml")
            ET.ElementTree(_build_xml()).write(xml_path, encoding="utf-8")
            out = os.path.join(tmp, "out")
            os.mkdir(out)
            subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", out,
                 "--xml", xml_path, "--overrides", OVERRIDES,
                 "--master", os.path.join(tmp, "none.md")],
                check=True, capture_output=True, text=True,
            )
            with open(os.path.join(out, "q-bridge.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        self.assertEqual(doc["attributes"]["dot1qvlanindex"]["sources"]["mops"]["read"]["table"], "dot1qVlanStaticEntry")


if __name__ == "__main__":
    unittest.main()
