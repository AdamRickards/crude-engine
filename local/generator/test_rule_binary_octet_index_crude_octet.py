"""Unit tests for generator rule: binary_octet_index_crude_octet (#430).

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


def _build_xml(fixed_size="16"):
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="HM2-L2REDUNDANCY-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.248.11.40.1", Parent="", name="hm2MrpTable")
    # Entry 1: fixed-size OCTET STRING index (16-byte UUID) -> key_tag: crude_octet
    e1 = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2MrpTable", access="not accessible", name="hm2MrpEntry", status="current")
    ET.SubElement(e1, "Syntax", name="Hm2MrpEntry")
    ET.SubElement(ET.SubElement(e1, "Index"), "Value", name="hm2MrpDomainID")
    c1 = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2MrpEntry", access="read only", name="hm2MrpDomainID", status="current")
    s1 = ET.SubElement(c1, "Syntax", name="OCTET STRING")
    ET.SubElement(s1, "Range", value=fixed_size)
    c2 = ET.SubElement(d, "ObjectType", OID="2", Parent="hm2MrpEntry", access="read write", name="hm2MrpDomainName", status="current")
    ET.SubElement(c2, "Syntax", name="DisplayString")

    # Entry 2: variable-length OCTET STRING index (1..16) -> keeps key_tag: to_hex_decode
    e2 = ET.SubElement(d, "ObjectType", OID="2", Parent="hm2MrpTable", access="not accessible", name="hm2TextEntry", status="current")
    ET.SubElement(e2, "Syntax", name="Hm2TextEntry")
    ET.SubElement(ET.SubElement(e2, "Index"), "Value", name="hm2TextName")
    t1 = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2TextEntry", access="read only", name="hm2TextName", status="current")
    s2 = ET.SubElement(t1, "Syntax", name="OCTET STRING")
    ET.SubElement(s2, "Range", value="1", upperValue="16")
    t2 = ET.SubElement(d, "ObjectType", OID="2", Parent="hm2TextEntry", access="read only", name="hm2TextVal", status="current")
    ET.SubElement(t2, "Syntax", name="Integer32")
    return root


def _emit(tmp, root):
    xml_path = os.path.join(tmp, "mib.xml")
    ET.ElementTree(root).write(xml_path, encoding="utf-8")
    out = os.path.join(tmp, "out")
    os.mkdir(out)
    res = subprocess.run(
        [sys.executable, GENERATOR, "--isolated", "--outdir", out,
         "--xml", xml_path,
         "--overrides", os.path.join(tmp, "none.yaml"),
         "--master", os.path.join(tmp, "none.md")],
        capture_output=True, text=True,
    )
    doc = None
    path = os.path.join(out, "l2redundancy.yaml")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
    return res, doc


class TestBinaryOctetIndexCrudeOctet(unittest.TestCase):
    def test_fixed_size_octet_string_index_emits_crude_octet_and_variable_keeps_hex_decode(self):
        """Claim: a table indexed by a fixed-size OCTET STRING emits mops key_tag crude_octet, and a variable-length OCTET STRING index keeps to_hex_decode."""
        with tempfile.TemporaryDirectory(prefix="bin-octet-test-") as tmp:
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
            with open(os.path.join(out, "l2redundancy.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        self.assertEqual(doc["attributes"]["hm2mrpdomainname"]["sources"]["mops"]["read"]["key_tag"], "crude_octet")
        self.assertEqual(doc["attributes"]["hm2textval"]["sources"]["mops"]["read"]["key_tag"], "to_hex_decode")

    def test_variable_length_octet_string_index_keeps_hex_decode(self):
        """Guard: a variable-length OCTET STRING index (SIZE 1..16) is not treated as fixed and keeps mops key_tag to_hex_decode."""
        with tempfile.TemporaryDirectory(prefix="bin-octet-test-") as tmp:
            res, doc = _emit(tmp, _build_xml())
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(doc["attributes"]["hm2textval"]["sources"]["mops"]["read"]["key_tag"], "to_hex_decode")

    def test_ifnt_invalid_fixed_octet_size_is_flagged(self):
        """Ifn't: a fixed OCTET STRING index SIZE that is not a positive integer is refused; the generator exits non-zero with 'binary_octet_index_crude_octet refused'."""
        for bad in ("0", "abc"):
            with tempfile.TemporaryDirectory(prefix="bin-octet-test-") as tmp:
                res, _ = _emit(tmp, _build_xml(bad))
            self.assertNotEqual(res.returncode, 0, bad)
            self.assertIn("binary_octet_index_crude_octet refused", res.stderr, bad)


if __name__ == "__main__":
    unittest.main()
