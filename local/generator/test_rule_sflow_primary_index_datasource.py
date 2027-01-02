"""Unit tests for generator rule: sflow_primary_index_datasource.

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
    idx = ET.SubElement(e, "Index")
    ET.SubElement(idx, "Value", name="sFlowFsDataSource")
    ET.SubElement(idx, "Value", name="sFlowFsInstance")
    for oid, name in [("1", "sFlowFsDataSource"), ("2", "sFlowFsInstance"), ("3", "sFlowFsReceiver")]:
        o = ET.SubElement(d, "ObjectType", OID=oid, Parent="sFlowFsEntry", access="read write", name=name, status="current")
        ET.SubElement(o, "Syntax", name="Integer32")
    return root


class TestSflowPrimaryIndexDatasource(unittest.TestCase):
    def test_sflow_fs_entry_uses_datasource_as_primary_index_field(self):
        with tempfile.TemporaryDirectory(prefix="sflow-idx-test-") as tmp:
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
        for attr in ("sflowfsdatasource", "sflowfsinstance", "sflowfsreceiver"):
            mops = doc["attributes"][attr]["sources"]["mops"]["read"]
            self.assertEqual(mops["index_field"], "sFlowFsDataSource")
            self.assertEqual(mops["index_fields"], ["sFlowFsDataSource", "sFlowFsInstance"])


if __name__ == "__main__":
    unittest.main()
