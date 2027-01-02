"""Unit tests for generator rule: mops_table_override_declared (#80/#243).

Runs offline using synthetic MIB XML + local/generator/overrides.yaml into a TEMP dir.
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
OVERRIDES = os.path.join(HERE, "overrides.yaml")


def _build_xml():
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="Q-BRIDGE-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.2.1.17.7.1.4.2", Parent="", name="dot1qVlanCurrentTable")
    e = ET.SubElement(d, "ObjectType", OID="1", Parent="dot1qVlanCurrentTable", access="not accessible", name="dot1qVlanCurrentEntry", status="current")
    ET.SubElement(e, "Syntax", name="Dot1qVlanCurrentEntry")
    idx = ET.SubElement(e, "Index")
    ET.SubElement(idx, "Value", name="dot1qVlanTimeMark")
    ET.SubElement(idx, "Value", name="dot1qVlanIndex")
    o = ET.SubElement(d, "ObjectType", OID="2", Parent="dot1qVlanCurrentEntry", access="not accessible", name="dot1qVlanIndex", status="current")
    ET.SubElement(o, "Syntax", name="VlanIndex")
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

class TestMopsTableOverrideDeclared(unittest.TestCase):
    def test_dot1qvlanindex_reads_dot1qVlanStaticEntry(self):
        """Claim: the declared dot1qvlanindex override makes the MOPS read of dot1qVlanIndex use dot1qVlanStaticEntry."""
        with tempfile.TemporaryDirectory(prefix="mops-tbl-test-") as tmp:
            xml_path = os.path.join(tmp, "mib.xml")
            ET.ElementTree(_build_xml()).write(xml_path, encoding="utf-8")
            out = os.path.join(tmp, "out")
            os.mkdir(out)
            subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", out,
                 "--xml", xml_path, "--overrides", OVERRIDES,
                 "--master", os.path.join(tmp, "none.md")],
                check=True, capture_output=True, text=True,
            )
            with open(os.path.join(out, "q-bridge.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        self.assertEqual(doc["attributes"]["dot1qvlanindex"]["sources"]["mops"]["read"]["table"], "dot1qVlanStaticEntry")


class TestRetrofitTwins(unittest.TestCase):
    def test_ifnt_invalid_declared_mops_table_is_flagged(self):
        """Ifn't: a declared MOPS table override that is empty, not a name, or an entry not indexed by dot1qVlanIndex is refused; the generator exits non-zero with 'mops_table_override_declared refused'."""
        for bad in ("", 7, ["dot1qVlanStaticEntry"], "otherEntry"):
            with self.subTest(table=bad):
                root = _build_xml()
                d = root.find("MIB/Definition")
                e = ET.SubElement(d, "ObjectType", OID="9", Parent="dot1qVlanCurrentTable", access="not accessible", name="otherEntry", status="current")
                ET.SubElement(ET.SubElement(e, "Index"), "Value", name="otherIndex")
                res, _ = _run_retrofit(root, {"sources": {"dot1qvlanindex": {"table": bad}}})
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("mops_table_override_declared refused", res.stderr)



def _static_table(root, accessible=True):
    d = root.find("MIB/Definition")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.2.1.17.7.1.4.3", Parent="", name="dot1qVlanStaticTable")
    e = ET.SubElement(d, "ObjectType", OID="1", Parent="dot1qVlanStaticTable", access="not accessible", name="dot1qVlanStaticEntry", status="current")
    ET.SubElement(e, "Syntax", name="Dot1qVlanStaticEntry")
    ET.SubElement(ET.SubElement(e, "Index"), "Value", name="dot1qVlanIndex")
    o = ET.SubElement(d, "ObjectType", OID="1", Parent="dot1qVlanStaticEntry",
                      access="read create" if accessible else "not accessible", name="dot1qVlanStaticName", status="current")
    ET.SubElement(o, "Syntax", name="OCTET STRING")
    return root


class TestDeclaredTableSnmpSibling(unittest.TestCase):
    def test_declared_static_table_moves_snmp_walk_to_static_sibling(self):
        """Claim: dot1qVlanIndex declared with table dot1qVlanStaticEntry walks the accessible static-table sibling over SNMP, with index_fields, value_from_index and key_field dot1qVlanIndex, instead of the not-accessible current-table index OID."""
        with tempfile.TemporaryDirectory(prefix="mops-tbl-snmp-") as tmp:
            res, attrs = _run_retrofit(_static_table(_build_xml()), OVERRIDES)
        self.assertEqual(res.returncode, 0, res.stderr)
        snmp = attrs["dot1qvlanindex"]["sources"]["snmp"]["read"]
        self.assertTrue(snmp["oid"].endswith(".4.3.1.1"), snmp["oid"])
        self.assertEqual(snmp["index_fields"], [{"name": "dot1qVlanIndex", "type": "integer"}])
        self.assertEqual(snmp["value_from_index"], "dot1qVlanIndex")
        self.assertEqual(snmp["key_field"], "dot1qVlanIndex")
        self.assertEqual(attrs["dot1qvlanindex"]["sources"]["mops"]["read"]["table"], "dot1qVlanStaticEntry")

    def test_undeclared_vlan_index_keeps_current_table_oid(self):
        """Guard: without a declared table, dot1qVlanIndex keeps the emitted current-table OID and gains no index_fields."""
        with tempfile.TemporaryDirectory(prefix="mops-tbl-snmp-") as tmp:
            res, attrs = _run_retrofit(_static_table(_build_xml()), {"sources": {}})
        self.assertEqual(res.returncode, 0, res.stderr)
        snmp = attrs["dot1qvlanindex"]["sources"]["snmp"]["read"]
        self.assertTrue(snmp["oid"].endswith(".4.2.1.2"), snmp["oid"])
        self.assertNotIn("index_fields", snmp)

    def test_ifnt_declared_table_without_accessible_column_signals_error(self):
        """Ifn't: a declared table whose columns are all not-accessible leaves no sibling to walk; the generator exits non-zero with 'mops_table_override_declared refused'."""
        with tempfile.TemporaryDirectory(prefix="mops-tbl-snmp-") as tmp:
            res, _ = _run_retrofit(_static_table(_build_xml(), accessible=False), OVERRIDES)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("mops_table_override_declared refused", res.stderr)
        self.assertIn("no accessible column", res.stderr)

if __name__ == "__main__":
    unittest.main()
