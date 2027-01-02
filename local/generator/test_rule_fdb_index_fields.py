"""Unit tests for fdb_index_fields. Offline TEMP emits only."""
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
GENERATOR = os.path.join(HERE, "batch_generate_MIB.py")


def col(d, oid, parent, name, syntax, access="read only"):
    o = ET.SubElement(d, "ObjectType", OID=str(oid), Parent=parent, name=name, access=access, status="current")
    ET.SubElement(o, "Syntax", name=syntax)
    return o


def emit(index=("dot1qFdbId", "dot1qTpFdbAddress"), module="Q-BRIDGE-MIB"):
    root = ET.Element("MIB-CONTAINER")
    d = ET.SubElement(ET.SubElement(root, "MIB"), "Definition", name=module)
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.2.1.17.7", Parent="", name="testRoot")
    tc = ET.SubElement(d, "TextualConvention", name="MacAddress")
    syn = ET.SubElement(tc, "Syntax", name="OCTET STRING")
    ET.SubElement(syn, "Range", value="6")
    for i, (entry, idx) in enumerate([("dot1qTpFdbEntry", index), ("dot1qTpGroupEntry", index)], 1):
        e = col(d, i, "testRoot", entry, entry[0].upper() + entry[1:], "not accessible")
        ix = ET.SubElement(e, "Index")
        for name in idx:
            ET.SubElement(ix, "Value", name=name)
    col(d, 1, "dot1qTpFdbEntry", "dot1qTpFdbAddress", "MacAddress", "not accessible")
    col(d, 2, "dot1qTpFdbEntry", "dot1qTpFdbPort", "INTEGER")
    col(d, 3, "dot1qTpFdbEntry", "dot1qTpFdbStatus", "INTEGER")
    col(d, 1, "dot1qTpGroupEntry", "dot1qFdbId", "Unsigned32", "not accessible")
    col(d, 2, "dot1qTpGroupEntry", "otherColumn", "INTEGER")
    with tempfile.TemporaryDirectory(prefix="fdb-index-test-") as tmp:
        xml = os.path.join(tmp, "mib.xml")
        ET.ElementTree(root).write(xml, encoding="utf-8")
        out = os.path.join(tmp, "out")
        subprocess.run([sys.executable, GENERATOR, "--isolated", "--outdir", out, "--xml", xml,
                        "--overrides", os.path.join(tmp, "none.yaml"),
                        "--master", os.path.join(tmp, "none.md")],
                       check=True, capture_output=True, text=True)
        name = module.replace("HM2-", "").replace("-MIB", "").lower() + ".yaml"
        with open(os.path.join(out, name), encoding="utf-8") as f:
            return yaml.safe_load(f)["attributes"]


class TestFdbIndexFields(unittest.TestCase):
    def test_readable_fdb_columns_decompose_mib_index(self):
        a = emit()
        expected = [{"name": "dot1qFdbId", "type": "integer"},
                    {"name": "dot1qTpFdbAddress", "type": "fixed_string", "size": 6}]
        for name, suffix in (("dot1qtpfdbport", ".2"), ("dot1qtpfdbstatus", ".3")):
            read = a[name]["sources"]["snmp"]["read"]
            self.assertEqual(read["index_fields"], expected)
            self.assertEqual(read["key_field"], "dot1qTpFdbAddress")
            self.assertTrue(read["oid"].endswith(suffix))
            self.assertNotIn("value_from_index", read)

    def test_index_order_comes_from_mib(self):
        a = emit(index=("dot1qTpFdbAddress", "dot1qFdbId"))
        read = a["dot1qtpfdbport"]["sources"]["snmp"]["read"]
        self.assertEqual([x["name"] for x in read["index_fields"]], ["dot1qTpFdbAddress", "dot1qFdbId"])
        self.assertEqual(read["key_field"], "dot1qFdbId")

    def test_other_table_module_and_inaccessible_index_unchanged(self):
        a = emit()
        for name in ("othercolumn", "dot1qtpfdbaddress"):
            self.assertNotIn("index_fields", a[name]["sources"]["snmp"]["read"])
        other = emit(module="BRIDGE-MIB")
        self.assertNotIn("index_fields", other["dot1qtpfdbport"]["sources"]["snmp"]["read"])


if __name__ == "__main__":
    unittest.main()
