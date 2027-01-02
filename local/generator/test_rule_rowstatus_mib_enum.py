"""Unit tests for rowstatus_mib_enum. Offline TEMP emits only."""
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
ROW_STATUS = [
    ("active", "1"), ("notInService", "2"), ("notReady", "3"),
    ("createAndGo", "4"), ("createAndWait", "5"), ("destroy", "6"),
]


def emit(enumerations=ROW_STATUS, overrides=None, include_tc=True):
    root = ET.Element("MIB-CONTAINER")
    d = ET.SubElement(ET.SubElement(root, "MIB"), "Definition", name="HM2-L2REDUNDANCY-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.248.11.40", Parent="", name="testRoot")
    if include_tc:
        tc = ET.SubElement(d, "TextualConvention", name="RowStatus")
        syn = ET.SubElement(tc, "Syntax", name="INTEGER")
        for name, value in enumerations:
            ET.SubElement(syn, "Enumeration", name=name, value=value)
    e = ET.SubElement(d, "ObjectType", OID="1", Parent="testRoot", name="testEntry", access="not accessible")
    ET.SubElement(e, "Syntax", name="TestEntry")
    ET.SubElement(ET.SubElement(e, "Index"), "Value", name="testIndex")
    for i, (name, syntax) in enumerate([
        ("testIndex", "Integer32"), ("testRowStatus", "RowStatus"), ("testEnabled", "TruthValue")
    ], 1):
        o = ET.SubElement(d, "ObjectType", OID=str(i), Parent="testEntry", name=name, access="read create")
        ET.SubElement(o, "Syntax", name=syntax)
    with tempfile.TemporaryDirectory(prefix="rowstatus-test-") as tmp:
        xml = os.path.join(tmp, "mib.xml")
        ET.ElementTree(root).write(xml, encoding="utf-8")
        ov = os.path.join(tmp, "overrides.yaml")
        if overrides is not None:
            with open(ov, "w", encoding="utf-8") as f:
                yaml.safe_dump(overrides, f)
        out = os.path.join(tmp, "out")
        p = subprocess.run([sys.executable, GENERATOR, "--isolated", "--outdir", out, "--xml", xml,
                            "--overrides", ov, "--master", os.path.join(tmp, "none.md")],
                           capture_output=True, text=True)
        if p.returncode:
            return p, None
        with open(os.path.join(out, "l2redundancy.yaml"), encoding="utf-8") as f:
            return p, yaml.safe_load(f)


def require_generator_success(process):
    """Raise the diagnostic emitted by a generator process that failed."""
    if process.returncode:
        raise ValueError(process.stderr.strip())


class TestRowStatusMibEnum(unittest.TestCase):
    def test_emits_all_mib_labels_on_snmp_and_mops(self):
        """Both SNMP and MOPS map RowStatus to all six MIB enum labels while keeping its type integer."""
        p, doc = emit()
        self.assertEqual(p.returncode, 0, p.stderr)
        expected = {value: name for name, value in ROW_STATUS}
        self.assertEqual(doc["value_maps"]["testrowstatus_mib"], expected)
        attr = doc["attributes"]["testrowstatus"]
        self.assertEqual(attr["type"], "integer")
        self.assertEqual(attr["access"], "crud")
        self.assertEqual(attr["create_method"], "createAndWait")
        for protocol in ("snmp", "mops"):
            self.assertEqual(attr["sources"][protocol]["value_map"], "testrowstatus_mib")
        self.assertTrue(all(isinstance(v, str) for v in doc["value_maps"]["testrowstatus_mib"].values()))
        self.assertEqual(doc["schemas"]["read_l2redundancy"]["defaults"]["testrowstatus"], 0)

        self.assertNotIn("value_map", doc["attributes"]["testindex"]["sources"]["snmp"])

    def test_labels_are_taken_from_input_tc(self):
        """The emitted RowStatus value map contains exactly the labels declared by the input textual convention."""
        p, doc = emit(enumerations=[("customActive", "1"), ("customDestroy", "6")])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(doc["value_maps"]["testrowstatus_mib"], {"1": "customActive", "6": "customDestroy"})

    def test_ifnt_rowstatus_override_is_nonboolean_signals_error(self):
        """If an override tries to make a RowStatus object boolean, generation stops and signals that RowStatus cannot be boolean."""
        p, _ = emit(overrides={"type": {"testrowstatus": "boolean"}})
        with self.assertRaisesRegex(ValueError, re.escape("cannot be overridden to boolean")):
            require_generator_success(p)


if __name__ == "__main__":
    unittest.main()
