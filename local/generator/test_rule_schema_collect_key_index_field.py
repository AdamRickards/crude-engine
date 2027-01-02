"""Unit tests for generator rule: schema_collect_key_index_field.

Runs offline using synthetic MIB XML + overrides.yaml into a TEMP dir.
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


def _build_xml():
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="HM2-DEVMGMT-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.248.11.10.1.3", Parent="", name="hm2DevMgmtSwTable")
    e = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2DevMgmtSwTable", access="not accessible", name="hm2DevMgmtSwEntry", status="current")
    ET.SubElement(e, "Syntax", name="Hm2DevMgmtSwEntry")
    idx = ET.SubElement(e, "Index")
    ET.SubElement(idx, "Value", name="hm2DevMgmtSwFileLocation")
    ET.SubElement(idx, "Value", name="hm2DevMgmtSwFileType")
    ET.SubElement(idx, "Value", name="hm2DevMgmtSwFileIdx")
    o = ET.SubElement(d, "ObjectType", OID="4", Parent="hm2DevMgmtSwEntry", access="read only", name="hm2DevMgmtSwVersion", status="current")
    ET.SubElement(o, "Syntax", name="DisplayString")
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

class TestSchemaCollectKeyIndexField(unittest.TestCase):
    def test_declared_index_field_override_sets_mops_index_field(self):
        """Claim: the declared hm2devmgmtswversion index_field override sets the MOPS index_field to hm2DevMgmtSwFileLocation."""
        with tempfile.TemporaryDirectory(prefix="sck-test-") as tmp:
            xml_path = os.path.join(tmp, "mib.xml")
            ET.ElementTree(_build_xml()).write(xml_path, encoding="utf-8")
            ov_path = os.path.join(tmp, "overrides.yaml")
            with open(ov_path, "w", encoding="utf-8") as fh:
                yaml.safe_dump({"sources": {"hm2devmgmtswversion": {"index_field": "hm2DevMgmtSwFileLocation"}}}, fh)
            out = os.path.join(tmp, "out")
            os.mkdir(out)
            subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", out,
                 "--xml", xml_path, "--overrides", ov_path,
                 "--master", os.path.join(tmp, "none.md")],
                check=True, capture_output=True, text=True,
            )
            with open(os.path.join(out, "devmgmt.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        self.assertEqual(doc["attributes"]["hm2devmgmtswversion"]["sources"]["mops"]["read"]["index_field"], "hm2DevMgmtSwFileLocation")


class TestRetrofitTwins(unittest.TestCase):
    def test_ifnt_override_index_field_not_in_mib_index_is_flagged(self):
        """Ifn't: a declared index_field override that is not an INDEX column of the attribute's MIB entry (non-index column hm2DevMgmtSwVersion, unknown name, or empty) is refused; the generator exits non-zero with 'schema_collect_key_index_field refused'."""
        for bad in ("hm2DevMgmtSwVersion", "noSuchIndex", ""):
            with self.subTest(index_field=bad):
                res, _ = _run_retrofit(_build_xml(), {"sources": {"hm2devmgmtswversion": {"index_field": bad}}})
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("schema_collect_key_index_field refused", res.stderr)


if __name__ == "__main__":
    unittest.main()
