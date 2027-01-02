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



def _run_retrofit(root, overrides=None):
    with tempfile.TemporaryDirectory(prefix="retrofit-twin-") as tmp:
        xml_path = os.path.join(tmp, "mib.xml")
        ET.ElementTree(root).write(xml_path, encoding="utf-8")
        out = os.path.join(tmp, "out")
        ov = os.path.join(tmp, "none.yaml")
        if isinstance(overrides, dict):
            ov = os.path.join(tmp, "ov.yaml")
            with open(ov, "w", encoding="utf-8") as fh:
                yaml.safe_dump(overrides, fh)
        elif isinstance(overrides, str):
            ov = overrides
        res = subprocess.run(
            [sys.executable, GENERATOR, "--isolated", "--outdir", out,
             "--xml", xml_path, "--overrides", ov,
             "--master", os.path.join(tmp, "none.md")],
            capture_output=True, text=True,
        )
        attrs = {}
        if os.path.isdir(out):
            for fn in os.listdir(out):
                if fn.endswith(".yaml") and fn != "context-sources.yaml":
                    with open(os.path.join(out, fn), encoding="utf-8") as fh:
                        attrs.update((yaml.safe_load(fh) or {}).get("attributes") or {})
        return res, attrs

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
        """Claim: every object whose MIB syntax is MacAddress, including a scalar, emits SNMP value_format mac, and no other object does."""
        mac = {name for name, a in self.attrs.items() if a["syntax"] == "MacAddress"}
        self.assertEqual(mac, {"fdbaddress", "otheraddress", "basebridgeaddress"})
        for name, a in self.attrs.items():
            read = a["sources"]["snmp"]["read"]
            if name in mac:
                self.assertEqual(read.get("value_format"), "mac", name)
            else:
                self.assertNotIn("value_format", read, name)

    def test_mac_index_formats_keys_for_all_columns_and_augmented_table(self):
        """Claim: when the selected INDEX column is a MacAddress, every column of the table and of an augmenting table emits SNMP key_format mac."""
        for name in ("fdbaddress", "fdbport", "fdbid", "extvalue"):
            self.assertEqual(self.snmp(name).get("key_format"), "mac", name)
        self.assertNotIn("value_format", self.snmp("fdbport"))

    def test_non_mac_selected_index_is_not_formatted_as_mac(self):
        """Guard: a table whose selected INDEX column is not MacAddress gets no key_format mac, and OCTET STRING or PhysAddress objects get no value_format mac."""
        for name in ("otheraddress", "otherid", "othermaclikename", "otherphys", "basebridgeaddress"):
            self.assertNotIn("key_format", self.snmp(name), name)
        for name in ("othermaclikename", "otherphys"):
            self.assertNotIn("value_format", self.snmp(name), name)


class TestRetrofitTwins(unittest.TestCase):
    def test_ifnt_malformed_macaddress_tc_is_flagged(self):
        """Ifn't: a MacAddress textual convention that is not OCTET STRING (SIZE (6)) is refused; the generator exits non-zero with 'mac_address_syntax_format refused'."""
        for base, size in (("Integer32", None), ("OCTET STRING", "8")):
            with self.subTest(base=base, size=size):
                root = build_xml()
                tc = ET.SubElement(root.find("MIB/Definition"), "TextualConvention", name="MacAddress")
                syn = ET.SubElement(tc, "Syntax", name=base)
                if size:
                    ET.SubElement(syn, "Range", value=size)
                res, _ = _run_retrofit(root)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("mac_address_syntax_format refused", res.stderr)

    def test_six_octet_macaddress_tc_is_accepted(self):
        """Claim: a MacAddress textual convention defined as OCTET STRING (SIZE (6)) is accepted and emits SNMP value_format mac."""
        root = build_xml()
        tc = ET.SubElement(root.find("MIB/Definition"), "TextualConvention", name="MacAddress")
        syn = ET.SubElement(tc, "Syntax", name="OCTET STRING")
        ET.SubElement(syn, "Range", value="6")
        res, attrs = _run_retrofit(root)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(attrs["fdbaddress"]["sources"]["snmp"]["read"]["value_format"], "mac")


if __name__ == "__main__":
    unittest.main()
