"""Unit tests for generator rule: sflow_datasource_key_tag_crude_text.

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
    d = ET.SubElement(mib, "Definition", name="SFLOW-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.14706.1.1.5", Parent="", name="sFlowFsTable")
    e = ET.SubElement(d, "ObjectType", OID="1", Parent="sFlowFsTable", access="not accessible", name="sFlowFsEntry", status="current")
    ET.SubElement(e, "Syntax", name="SFlowFsEntry")
    ET.SubElement(ET.SubElement(e, "Index"), "Value", name="sFlowFsDataSource")
    o1 = ET.SubElement(d, "ObjectType", OID="1", Parent="sFlowFsEntry", access="read only", name="sFlowFsDataSource", status="current")
    ET.SubElement(o1, "Syntax", name="DataSource")
    o2 = ET.SubElement(d, "ObjectType", OID="3", Parent="sFlowFsEntry", access="read write", name="sFlowFsReceiver", status="current")
    ET.SubElement(o2, "Syntax", name="Integer32")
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

class TestSflowDatasourceKeyTag(unittest.TestCase):
    def test_sflow_datasource_emits_snmp_key_tag_crude_text(self):
        """Claim: sFlowFsDataSource emits SNMP key_tag crude_text, and the sibling sFlowFsReceiver gets no key_tag."""
        with tempfile.TemporaryDirectory(prefix="sflow-kt-test-") as tmp:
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
            with open(os.path.join(out, "sflow.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        self.assertEqual(doc["attributes"]["sflowfsdatasource"]["sources"]["snmp"]["read"]["key_tag"], "crude_text")
        self.assertNotIn("key_tag", doc["attributes"]["sflowfsreceiver"]["sources"]["snmp"]["read"])


class TestRetrofitTwins(unittest.TestCase):
    def test_ifnt_sflow_datasource_non_oid_syntax_is_flagged(self):
        """Ifn't: an sFlow data source whose syntax is not an OBJECT IDENTIFIER data source (Integer32, or SFlowDataSource based on Integer32) is refused; the generator exits non-zero with 'sflow_datasource_key_tag_crude_text refused'."""
        for bad in ("Integer32", "SFlowDataSource"):
            with self.subTest(syntax=bad):
                root = _build_xml()
                obj = next(o for o in root.iter("ObjectType") if o.get("name") == "sFlowFsDataSource")
                obj.find("Syntax").set("name", bad)
                if bad == "SFlowDataSource":
                    tc = ET.SubElement(root.find("MIB/Definition"), "TextualConvention", name="SFlowDataSource")
                    ET.SubElement(tc, "Syntax", name="Integer32")
                res, _ = _run_retrofit(root)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("sflow_datasource_key_tag_crude_text refused", res.stderr)


if __name__ == "__main__":
    unittest.main()
