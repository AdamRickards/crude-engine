"""Unit tests for generator rule: snmp_call_budget_no_gather.

Runs offline using synthetic MIB XML + declared call_budget.yaml into a TEMP dir.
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
CALL_BUDGET = os.path.join(HERE, "inputs", "call_budget.yaml")


def _build_xml():
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="HM2-DEVMGMT-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.248.11.10.1.6", Parent="", name="hm2IfaceTable")
    entry = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2IfaceTable", access="not accessible", name="hm2IfaceEntry", status="current")
    ET.SubElement(entry, "Syntax", name="Hm2IfaceEntry")
    idx = ET.SubElement(entry, "Index")
    ET.SubElement(idx, "Value", name="ifIndex")
    for oid, name in [("3", "hm2IfaceCableCrossing"), ("5", "hm2IfaceAutoPowerDown"), ("9", "hm2IfaceNormalLeaf")]:
        o = ET.SubElement(d, "ObjectType", OID=oid, Parent="hm2IfaceEntry", access="read write", name=name, status="current")
        ET.SubElement(o, "Syntax", name="INTEGER")
    return root


class TestSnmpCallBudgetNoGather(unittest.TestCase):
    def test_declared_input_has_19_entries_with_method_and_evidence(self):
        with open(CALL_BUDGET, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        self.assertEqual(data["rule"], "snmp_call_budget_no_gather")
        items = data["no_gather"]
        self.assertEqual(len(items), 19)
        for item in items:
            self.assertTrue(item.get("attribute"))
            self.assertTrue(item.get("method"))
            self.assertTrue(item.get("evidence"))

    def test_no_gather_moves_snmp_read_to_write_and_keeps_mops(self):
        with tempfile.TemporaryDirectory(prefix="call-budget-test-") as tmp:
            xml_path = os.path.join(tmp, "mib.xml")
            ET.ElementTree(_build_xml()).write(xml_path, encoding="utf-8")
            out = os.path.join(tmp, "out")
            os.mkdir(out)
            subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", out,
                 "--xml", xml_path, "--call-budget", CALL_BUDGET,
                 "--overrides", os.path.join(tmp, "none.yaml"),
                 "--master", os.path.join(tmp, "none.md")],
                check=True, capture_output=True, text=True,
            )
            with open(os.path.join(out, "devmgmt.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        # Budgeted leaves: no snmp.read, OID moved to snmp.write, mops.read intact
        for attr in ("hm2ifacecablecrossing", "hm2ifaceautopowerdown"):
            snmp = doc["attributes"][attr]["sources"]["snmp"]
            self.assertNotIn("read", snmp)
            self.assertIn("write", snmp)
            self.assertTrue(snmp["write"]["oid"].startswith("1.3.6.1.4.1.248.11.10.1.6.1."))
            self.assertIn("read", doc["attributes"][attr]["sources"]["mops"])
        # Non-budgeted sibling keeps snmp.read
        normal = doc["attributes"]["hm2ifacenormalleaf"]["sources"]["snmp"]
        self.assertIn("read", normal)
        self.assertNotIn("write", normal)


if __name__ == "__main__":
    unittest.main()
