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

class TestSflowPrimaryIndexDatasource(unittest.TestCase):
    def test_sflow_fs_entry_uses_datasource_as_primary_index_field(self):
        """Claim: every column of sFlowFsEntry emits MOPS index_field sFlowFsDataSource while keeping both INDEX columns in index_fields."""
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


class TestRetrofitTwins(unittest.TestCase):
    def test_ifnt_sflow_index_not_starting_with_datasource_is_flagged(self):
        """Ifn't: an sFlowFsEntry or sFlowCpEntry whose INDEX does not start with its DataSource column is refused; the generator exits non-zero with 'sflow_primary_index_datasource refused'."""
        for prefix in ("sFlowFs", "sFlowCp"):
            with self.subTest(entry=prefix + "Entry"):
                root = _build_xml()
                for el in root.iter():
                    for k, v in list(el.attrib.items()):
                        el.set(k, v.replace("sFlowFs", prefix))
                idx = next(root.iter("Index"))
                first = idx[0]
                idx.remove(first)
                idx.append(first)
                res, _ = _run_retrofit(root)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("sflow_primary_index_datasource refused", res.stderr)


if __name__ == "__main__":
    unittest.main()
