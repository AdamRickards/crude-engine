"""Unit tests for generator rules: mib_enum_label_value_map and two_value_enum_to_bool_positive_true.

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
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.248.11.99", Parent="", name="hm2TestRoot")

    # 1. Multi-value inline enum -> mib_enum_label_value_map (verbatim MIB labels)
    o1 = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2TestRoot", access="read write", name="hm2TestProtocol", status="current")
    s1 = ET.SubElement(o1, "Syntax", name="INTEGER")
    for v, n in [("1", "none"), ("2", "bootp"), ("3", "dhcp")]:
        ET.SubElement(s1, "Enumeration", value=v, name=n)

    # 2. Invertible two-value enum (enable/disable) -> two_value_enum_to_bool_positive_true
    o2 = ET.SubElement(d, "ObjectType", OID="2", Parent="hm2TestRoot", access="read write", name="hm2TestKeepalive", status="current")
    s2 = ET.SubElement(o2, "Syntax", name="INTEGER")
    ET.SubElement(s2, "Enumeration", value="1", name="enable")
    ET.SubElement(s2, "Enumeration", value="2", name="disable")

    # 3. TC enum -> mib_enum_label_value_map via TextualConvention
    tc = ET.SubElement(d, "TextualConvention", name="Hm2TestLevel")
    ts = ET.SubElement(tc, "Syntax", name="INTEGER")
    for v, n in [("1", "noAuthNoPriv"), ("2", "authNoPriv"), ("3", "authPriv")]:
        ET.SubElement(ts, "Enumeration", value=v, name=n)
    o3 = ET.SubElement(d, "ObjectType", OID="3", Parent="hm2TestRoot", access="read only", name="hm2TestSecLevel", status="current")
    ET.SubElement(o3, "Syntax", name="Hm2TestLevel")

    # 4. TruthValue / RowStatus -> must NOT get value_map
    o4 = ET.SubElement(d, "ObjectType", OID="4", Parent="hm2TestRoot", access="read write", name="hm2TestBool", status="current")
    ET.SubElement(o4, "Syntax", name="TruthValue")
    o5 = ET.SubElement(d, "ObjectType", OID="5", Parent="hm2TestRoot", access="read create", name="hm2TestRowStatus", status="current")
    s5 = ET.SubElement(o5, "Syntax", name="RowStatus")
    ET.SubElement(s5, "Enumeration", value="1", name="active")
    return root


class TestMibEnumValueMaps(unittest.TestCase):
    def test_emits_mib_enum_labels_and_two_value_bool_maps(self):
        with tempfile.TemporaryDirectory(prefix="enum-vm-test-") as tmp:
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
        vms = doc["value_maps"]
        self.assertEqual(vms["hm2testprotocol_mib"], {"1": "none", "2": "bootp", "3": "dhcp"})
        self.assertEqual(vms["hm2testkeepalive_mib"], {"1": True, "2": False})
        self.assertEqual(vms["hm2testseclevel_mib"], {"1": "noAuthNoPriv", "2": "authNoPriv", "3": "authPriv"})
        for attr in ("hm2testprotocol", "hm2testkeepalive", "hm2testseclevel"):
            self.assertEqual(doc["attributes"][attr]["sources"]["snmp"]["value_map"], f"{attr}_mib")
            self.assertEqual(doc["attributes"][attr]["sources"]["mops"]["value_map"], f"{attr}_mib")
        for attr in ("hm2testbool", "hm2testrowstatus"):
            self.assertNotIn("value_map", doc["attributes"][attr]["sources"]["snmp"])
            self.assertNotIn("value_map", doc["attributes"][attr]["sources"]["mops"])


    def test_supported_and_redguaranteed_positive_true(self):
        import sys
        sys.path.insert(0, HERE)
        import batch_generate_MIB as gen
        m1 = gen.build_enum_value_map("INTEGER", "string", enumerations=[{"value": "1", "name": "supported"}, {"value": "2", "name": "notSupported"}])
        self.assertEqual(m1, {"1": True, "2": False})
        m2 = gen.build_enum_value_map("INTEGER", "string", enumerations=[{"value": "1", "name": "redGuaranteed"}, {"value": "2", "name": "redNotGuaranteed"}])
        self.assertEqual(m2, {"1": True, "2": False})

if __name__ == "__main__":
    unittest.main()
