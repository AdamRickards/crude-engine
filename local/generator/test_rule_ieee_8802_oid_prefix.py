"""Unit tests for generator rule: ieee_8802_oid_prefix_1_0_8802 (#85/#162).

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


def _build_xml(leaf_oid="1", arc="8802"):
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="LLDP-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="0", Parent="iso", name="std")
    ET.SubElement(d, "ObjectIdentifier", OID=arc, Parent="std", name="iso8802")
    ET.SubElement(d, "ObjectIdentifier", OID="1", Parent="iso8802", name="ieee802dot1")
    ET.SubElement(d, "ObjectIdentifier", OID="1", Parent="ieee802dot1", name="ieee802dot1mibs")
    ET.SubElement(d, "ObjectIdentifier", OID="2", Parent="ieee802dot1mibs", name="lldpMIB")
    o = ET.SubElement(d, "ObjectType", OID=leaf_oid, Parent="lldpMIB", access="read only", name="lldpSampleScalar", status="current")
    ET.SubElement(o, "Syntax", name="Integer32")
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
    path = os.path.join(out, "lldp.yaml")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
    return res, doc


class TestIeee8802OidPrefix(unittest.TestCase):
    def test_iso_std_8802_emits_1_0_8802_not_mib2(self):
        """Claim: an object under iso.std.8802 emits its SNMP OID with the 1.0.8802 prefix, not the mib-2 prefix 1.3.6.1.2.1."""
        with tempfile.TemporaryDirectory(prefix="ieee8802-test-") as tmp:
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
            with open(os.path.join(out, "lldp.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        oid = doc["attributes"]["lldpsamplescalar"]["sources"]["snmp"]["read"]["oid"]
        self.assertEqual(oid, "1.0.8802.1.1.2.1")
        self.assertFalse(oid.startswith("1.3.6.1.2.1."))

    def test_ifnt_non_numeric_arc_under_8802_is_flagged(self):
        """Ifn't: an iso.std.8802 OID with a non-numeric arc is refused; the generator exits non-zero with 'ieee_8802_oid_prefix_1_0_8802 refused'."""
        with tempfile.TemporaryDirectory(prefix="ieee8802-test-") as tmp:
            res, _ = _emit(tmp, _build_xml(leaf_oid="x"))
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("ieee_8802_oid_prefix_1_0_8802 refused", res.stderr)


if __name__ == "__main__":
    unittest.main()
