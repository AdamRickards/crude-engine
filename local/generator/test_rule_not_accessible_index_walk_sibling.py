"""Unit tests for generator rule: not_accessible_index_walk_sibling_oid (#39/#176).

Runs offline using synthetic MIB XML into a TEMP dir. Never writes crude_engine/wire.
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


def _build_xml():
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="HM2-TEST-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.248.11.88.1", Parent="", name="hm2TestTable")
    entry = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2TestTable", access="not accessible", name="hm2TestEntry", status="current")
    ET.SubElement(entry, "Syntax", name="Hm2TestEntry")
    idx = ET.SubElement(entry, "Index")
    ET.SubElement(idx, "Value", name="hm2TestIndex")

    # not-accessible INDEX column (OID .1) -> must walk sibling .2 and extract from index
    c1 = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2TestEntry", access="not accessible", name="hm2TestIndex", status="current")
    ET.SubElement(c1, "Syntax", name="Integer32")

    # accessible sibling column (OID .2) -> keeps its own OID
    c2 = ET.SubElement(d, "ObjectType", OID="2", Parent="hm2TestEntry", access="read only", name="hm2TestStatus", status="current")
    ET.SubElement(c2, "Syntax", name="Integer32")
    return root


class TestNotAccessibleIndexWalkSibling(unittest.TestCase):
    def test_not_accessible_index_walks_first_accessible_sibling(self):
        with tempfile.TemporaryDirectory(prefix="na-idx-test-") as tmp:
            xml_path = os.path.join(tmp, "mib.xml")
            ET.ElementTree(_build_xml()).write(xml_path, encoding="utf-8")
            out = os.path.join(tmp, "out")
            os.mkdir(out)
            subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", out,
                 "--xml", xml_path,
                 "--overrides", os.path.join(tmp, "none.yaml"),
                 "--master", os.path.join(tmp, "none.md")],
                check=True, capture_output=True, text=True,
            )
            with open(os.path.join(out, "test.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        idx_snmp = doc["attributes"]["hm2testindex"]["sources"]["snmp"]["read"]
        sib_snmp = doc["attributes"]["hm2teststatus"]["sources"]["snmp"]["read"]
        self.assertEqual(idx_snmp["oid"], sib_snmp["oid"])
        self.assertEqual(idx_snmp["oid"], "1.3.6.1.4.1.248.11.88.1.1.2")
        self.assertEqual(idx_snmp["index_fields"], [{"name": "hm2TestIndex", "type": "integer"}])
        self.assertEqual(idx_snmp["value_from_index"], "hm2TestIndex")
        self.assertEqual(idx_snmp["key_field"], "hm2TestIndex")
        self.assertNotIn("value_from_index", sib_snmp)


if __name__ == "__main__":
    unittest.main()
