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


def _emit(tmp, call_budget):
    xml_path = os.path.join(tmp, "mib.xml")
    ET.ElementTree(_build_xml()).write(xml_path, encoding="utf-8")
    out = os.path.join(tmp, "out")
    os.mkdir(out)
    res = subprocess.run(
        [sys.executable, GENERATOR, "--isolated", "--outdir", out,
         "--xml", xml_path, "--call-budget", call_budget,
         "--overrides", os.path.join(tmp, "none.yaml"),
         "--master", os.path.join(tmp, "none.md")],
        capture_output=True, text=True,
    )
    doc = None
    path = os.path.join(out, "devmgmt.yaml")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
    return res, doc


class TestSnmpCallBudgetNoGather(unittest.TestCase):
    def test_declared_input_has_19_entries_with_method_and_evidence(self):
        """Claim: the declared call_budget.yaml input names rule snmp_call_budget_no_gather and lists 19 no_gather entries, each with attribute, method and evidence."""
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
        """Claim: a declared no_gather attribute emits sources.snmp.write with its OID and no sources.snmp.read, and keeps sources.mops.read."""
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

    def test_non_budgeted_sibling_keeps_snmp_read(self):
        """Guard: an attribute not listed in call_budget.yaml keeps sources.snmp.read and gets no sources.snmp.write."""
        with tempfile.TemporaryDirectory(prefix="call-budget-test-") as tmp:
            res, doc = _emit(tmp, CALL_BUDGET)
        self.assertEqual(res.returncode, 0, res.stderr)
        normal = doc["attributes"]["hm2ifacenormalleaf"]["sources"]["snmp"]
        self.assertIn("read", normal)
        self.assertNotIn("write", normal)

    def test_ifnt_entry_without_evidence_is_flagged(self):
        """Ifn't: a declared no_gather entry without evidence is refused; the generator exits non-zero with 'snmp_call_budget_no_gather refused'."""
        with tempfile.TemporaryDirectory(prefix="call-budget-test-") as tmp:
            bad = os.path.join(tmp, "bad_budget.yaml")
            with open(bad, "w", encoding="utf-8") as fh:
                yaml.safe_dump({"rule": "snmp_call_budget_no_gather", "no_gather": [
                    {"attribute": "hm2ifacecablecrossing", "method": "get_interfaces"}]},
                    fh)
            res, _ = _emit(tmp, bad)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("snmp_call_budget_no_gather refused", res.stderr)


if __name__ == "__main__":
    unittest.main()
