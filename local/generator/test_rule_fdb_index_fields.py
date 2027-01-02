"""Unit tests for fdb_index_fields. Offline TEMP emits only."""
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


def col(d, oid, parent, name, syntax, access="read only"):
    o = ET.SubElement(d, "ObjectType", OID=str(oid), Parent=parent, name=name, access=access, status="current")
    ET.SubElement(o, "Syntax", name=syntax)
    return o


def emit(index=("dot1qFdbId", "dot1qTpFdbAddress"), module="Q-BRIDGE-MIB", corrupt=None):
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
    if corrupt:
        for o in root.iter("ObjectType"):
            if o.get("name") == "dot1qTpFdbAddress":
                if corrupt == "missing":
                    o.remove(o.find("Syntax"))
                else:
                    o.find("Syntax").set("name", corrupt)
    with tempfile.TemporaryDirectory(prefix="fdb-index-test-") as tmp:
        xml = os.path.join(tmp, "mib.xml")
        ET.ElementTree(root).write(xml, encoding="utf-8")
        out = os.path.join(tmp, "out")
        if corrupt:
            return subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", out, "--xml", xml,
                 "--overrides", os.path.join(tmp, "none.yaml"),
                 "--master", os.path.join(tmp, "none.md")],
                capture_output=True, text=True)
        proc = subprocess.run([sys.executable, GENERATOR, "--isolated", "--outdir", out, "--xml", xml,
                        "--overrides", os.path.join(tmp, "none.yaml"),
                        "--master", os.path.join(tmp, "none.md")],
                       capture_output=True, text=True)
        require_generator_success(proc)
        name = module.replace("HM2-", "").replace("-MIB", "").lower() + ".yaml"
        with open(os.path.join(out, name), encoding="utf-8") as f:
            return yaml.safe_load(f)["attributes"]


def require_generator_success(process):
    """Raise the diagnostic emitted by a generator process that failed."""
    if process.returncode:
        raise ValueError(process.stderr.strip())


class TestFdbIndexFields(unittest.TestCase):
    def test_readable_fdb_columns_decompose_mib_index(self):
        """Readable FDB columns emit SNMP index fields derived from the MIB index and its textual conventions."""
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
        """Reversing the FDB INDEX in the MIB reverses the emitted SNMP index fields and changes the selected key."""
        a = emit(index=("dot1qTpFdbAddress", "dot1qFdbId"))
        read = a["dot1qtpfdbport"]["sources"]["snmp"]["read"]
        self.assertEqual([x["name"] for x in read["index_fields"]], ["dot1qTpFdbAddress", "dot1qFdbId"])
        self.assertEqual(read["key_field"], "dot1qFdbId")


    def test_ifnt_fdb_index_has_supported_syntax_signals_error(self):
        """If an FDB index has missing or unsupported MIB syntax, generation stops and names that index in an error."""
        missing = emit(corrupt="missing")
        with self.assertRaisesRegex(ValueError, re.escape("FDB index dot1qTpFdbAddress has no MIB syntax")):
            require_generator_success(missing)
        unsupported = emit(corrupt="TruthValue")
        with self.assertRaisesRegex(ValueError, re.escape("Unsupported FDB index syntax dot1qTpFdbAddress: TruthValue")):
            require_generator_success(unsupported)

    def test_not_accessible_fdb_address_key_field_matches_live(self):
        """The not-accessible FDB address emits the same INDEX-derived SNMP key_field as live wire."""
        with open(os.path.join(HERE, "..", "..", "crude_engine", "wire", "q-bridge.yaml"), encoding="utf-8") as f:
            live = yaml.safe_load(f)["attributes"]["dot1qtpfdbaddress"]["sources"]["snmp"]["read"]
        read = emit()["dot1qtpfdbaddress"]["sources"]["snmp"]["read"]
        self.assertEqual(live["key_field"], "dot1qTpFdbAddress")
        self.assertEqual(read.get("key_field"), live["key_field"])
        self.assertTrue(read["oid"].endswith(".1"))
        other = emit()["othercolumn"]["sources"]["snmp"]["read"]
        self.assertNotIn("key_field", other)
        reversed_read = emit(index=("dot1qTpFdbAddress", "dot1qFdbId"))["dot1qtpfdbaddress"]["sources"]["snmp"]["read"]
        self.assertEqual(reversed_read.get("key_field"), "dot1qFdbId")

    def test_ifnt_not_accessible_fdb_column_outside_index_signals_error(self):
        """Ifn't: a not-accessible FDB column that is not in the MIB INDEX stops generation with a signalled error."""
        with self.assertRaisesRegex(
            ValueError,
            re.escape("fdb_index_fields refused: not-accessible column dot1qTpFdbAddress is not an INDEX column"),
        ):
            emit(index=("dot1qFdbId",))

if __name__ == "__main__":
    unittest.main()
