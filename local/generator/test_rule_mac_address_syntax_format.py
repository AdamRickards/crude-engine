"""Unit tests for generator rule: mac_address_syntax_format.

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


def add_object(d, oid, parent, name, syntax, index=None, augments=None):
    attrs = {"OID": str(oid), "Parent": parent, "access": "read only", "name": name, "status": "current"}
    if augments:
        attrs["augments"] = augments
    o = ET.SubElement(d, "ObjectType", attrs)
    ET.SubElement(o, "Syntax", name=syntax)
    if index:
        idx = ET.SubElement(o, "Index")
        for i in index:
            ET.SubElement(idx, "Value", name=i)
    return o


def build_xml():
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="Q-BRIDGE-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.2.1.17.7.1.2", Parent="", name="macRoot")
    ET.SubElement(d, "ObjectIdentifier", OID="1", Parent="macRoot", name="bridgeRoot")

    add_object(d, 1, "macRoot", "fdbEntry", "FdbEntry", index=["fdbId", "fdbAddress"])
    add_object(d, 1, "fdbEntry", "fdbAddress", "MacAddress")
    add_object(d, 2, "fdbEntry", "fdbPort", "Integer32")
    add_object(d, 1, "macRoot", "extEntry", "ExtEntry", augments="fdbEntry")
    add_object(d, 1, "extEntry", "extValue", "Integer32")

    add_object(d, 2, "macRoot", "otherEntry", "OtherEntry", index=["otherAddress", "otherId"])
    add_object(d, 1, "otherEntry", "otherAddress", "MacAddress")
    add_object(d, 2, "otherEntry", "otherId", "Integer32")
    add_object(d, 3, "otherEntry", "otherMacLikeName", "OCTET STRING")
    add_object(d, 4, "otherEntry", "otherPhys", "PhysAddress")

    add_object(d, 3, "fdbEntry", "fdbId", "Integer32")
    add_object(d, 9, "bridgeRoot", "baseBridgeAddress", "MacAddress")
    return root


class TestMacAddressSyntaxFormat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="mac-format-test-") as tmp:
            xml_path = os.path.join(tmp, "mib.xml")
            ET.ElementTree(build_xml()).write(xml_path, encoding="utf-8")
            out = os.path.join(tmp, "out")
            subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", out, "--xml", xml_path,
                 "--overrides", os.path.join(tmp, "none.yaml"), "--master", os.path.join(tmp, "none.md")],
                check=True, capture_output=True, text=True,
            )
            with open(os.path.join(out, "q-bridge.yaml"), "r", encoding="utf-8") as fh:
                cls.attrs = yaml.safe_load(fh)["attributes"]

    def snmp(self, name):
        return self.attrs[name]["sources"]["snmp"]["read"]

    def test_every_macaddress_value_including_scalar(self):
        mac = {name for name, a in self.attrs.items() if a["syntax"] == "MacAddress"}
        self.assertEqual(mac, {"fdbaddress", "otheraddress", "basebridgeaddress"})
        for name, a in self.attrs.items():
            read = a["sources"]["snmp"]["read"]
            if name in mac:
                self.assertEqual(read.get("value_format"), "mac", name)
            else:
                self.assertNotIn("value_format", read, name)

    def test_mac_index_formats_keys_for_all_columns_and_augmented_table(self):
        for name in ("fdbaddress", "fdbport", "fdbid", "extvalue"):
            self.assertEqual(self.snmp(name).get("key_format"), "mac", name)
        self.assertNotIn("value_format", self.snmp("fdbport"))

    def test_non_mac_selected_index_is_not_formatted_as_mac(self):
        for name in ("otheraddress", "otherid", "othermaclikename", "otherphys", "basebridgeaddress"):
            self.assertNotIn("key_format", self.snmp(name), name)
        for name in ("othermaclikename", "otherphys"):
            self.assertNotIn("value_format", self.snmp(name), name)


if __name__ == "__main__":
    unittest.main()
