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


def _build_table_xml(sibling="lldpRemSysName", target_access="not accessible", sib_access="read only"):
    root = _build_xml()
    d = root.find("MIB/Definition")
    ET.SubElement(d, "ObjectIdentifier", OID="1", Parent="lldpMIB", name="lldpObjects")
    ET.SubElement(d, "ObjectIdentifier", OID="4", Parent="lldpObjects", name="lldpRemoteSystemsData")
    ET.SubElement(d, "ObjectIdentifier", OID="1", Parent="lldpRemoteSystemsData", name="lldpRemTable")
    entry = ET.SubElement(d, "ObjectType", OID="1", Parent="lldpRemTable", access="not accessible", name="lldpRemEntry", status="current")
    idx = ET.SubElement(entry, "Index")
    for n in ("lldpRemTimeMark", "lldpRemLocalPortNum", "lldpRemIndex"):
        ET.SubElement(idx, "Value", name=n)
    cols = [("1", "lldpRemTimeMark", "not accessible"), ("2", "lldpRemLocalPortNum", target_access),
            ("3", "lldpRemIndex", "not accessible"), ("4", "lldpRemChassisIdSubtype", "read only"),
            ("9", "lldpRemSysName", sib_access)]
    for oid, name, acc in cols:
        o = ET.SubElement(d, "ObjectType", OID=oid, Parent="lldpRemEntry", access=acc, name=name, status="current")
        ET.SubElement(o, "Syntax", name="Integer32")
    return root


def _emit_with_sibling(tmp, root, sibling):
    ov = os.path.join(tmp, "ov.yaml")
    with open(ov, "w", encoding="utf-8") as fh:
        fh.write("sources:\n  lldpremlocalportnum:\n    snmp_sibling: %s\n" % sibling)
    xml_path = os.path.join(tmp, "mib.xml")
    ET.ElementTree(root).write(xml_path, encoding="utf-8")
    out = os.path.join(tmp, "out")
    os.mkdir(out)
    res = subprocess.run(
        [sys.executable, GENERATOR, "--isolated", "--outdir", out,
         "--xml", xml_path, "--overrides", ov,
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


    def test_not_accessible_lldp_index_keeps_accessible_sibling_oid(self):
        """Claim: not-accessible INDEX lldpRemLocalPortNum declared with snmp_sibling lldpRemSysName emits the accessible sibling OID 1.0.8802.1.1.2.1.4.1.1.9 with value_from_index, not its own not-accessible index OID .2."""
        with tempfile.TemporaryDirectory(prefix="ieee8802-test-") as tmp:
            res, doc = _emit_with_sibling(tmp, _build_table_xml(), "lldpRemSysName")
        self.assertEqual(res.returncode, 0, res.stderr)
        snmp = doc["attributes"]["lldpremlocalportnum"]["sources"]["snmp"]["read"]
        self.assertEqual(snmp["oid"], "1.0.8802.1.1.2.1.4.1.1.9")
        self.assertEqual(snmp["value_from_index"], "lldpRemLocalPortNum")
        self.assertEqual([f["name"] for f in snmp["index_fields"]], ["lldpRemTimeMark", "lldpRemLocalPortNum", "lldpRemIndex"])

    def test_ifnt_snmp_sibling_not_accessible_is_flagged(self):
        """Ifn't: a declared snmp_sibling that is not an accessible column of the same entry (not-accessible lldpRemSysName, or lldpRemIndex) is refused; the generator exits non-zero with 'ieee_8802_oid_prefix_1_0_8802 refused'."""
        for sib, sib_access in (("lldpRemSysName", "not accessible"), ("lldpRemIndex", "read only")):
            with self.subTest(sibling=sib):
                with tempfile.TemporaryDirectory(prefix="ieee8802-test-") as tmp:
                    res, _ = _emit_with_sibling(tmp, _build_table_xml(sib_access=sib_access), sib)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("ieee_8802_oid_prefix_1_0_8802 refused", res.stderr)

    def test_ifnt_snmp_sibling_on_accessible_column_is_flagged(self):
        """Ifn't: snmp_sibling declared on a column that is not a not-accessible INDEX column (accessible lldpRemLocalPortNum) is refused; the generator exits non-zero with 'ieee_8802_oid_prefix_1_0_8802 refused'."""
        with tempfile.TemporaryDirectory(prefix="ieee8802-test-") as tmp:
            res, _ = _emit_with_sibling(tmp, _build_table_xml(target_access="read only"), "lldpRemSysName")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("ieee_8802_oid_prefix_1_0_8802 refused", res.stderr)


if __name__ == "__main__":
    unittest.main()
