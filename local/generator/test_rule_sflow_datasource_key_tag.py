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


class TestSflowDatasourceKeyTag(unittest.TestCase):
    def test_sflow_datasource_emits_snmp_key_tag_crude_text(self):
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


if __name__ == "__main__":
    unittest.main()
