"""Unit tests for generator rule: sysuptime_timeticks_to_seconds_math (#320).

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
    d = ET.SubElement(mib, "Definition", name="SNMPv2-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.2.1.1", Parent="", name="system")
    for oid, name in [("3", "sysUpTime"), ("4", "sysOtherTicks")]:
        o = ET.SubElement(d, "ObjectType", OID=oid, Parent="system", access="read only", name=name, status="current")
        ET.SubElement(o, "Syntax", name="TimeTicks")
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

class TestSysuptimeMath(unittest.TestCase):
    def test_sysuptime_emits_val_div_100_and_other_timeticks_untouched(self):
        """Claim: sysUpTime with syntax TimeTicks emits math 'val / 100' on snmp and mops, and another TimeTicks object gets no math."""
        with tempfile.TemporaryDirectory(prefix="sysup-test-") as tmp:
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
            with open(os.path.join(out, "snmpv2.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        self.assertEqual(doc["attributes"]["sysuptime"]["sources"]["snmp"]["read"]["math"], "val / 100")
        self.assertEqual(doc["attributes"]["sysuptime"]["sources"]["mops"]["read"]["math"], "val / 100")
        self.assertNotIn("math", doc["attributes"]["sysotherticks"]["sources"]["snmp"]["read"])
        self.assertNotIn("math", doc["attributes"]["sysotherticks"]["sources"]["mops"]["read"])


class TestRetrofitTwins(unittest.TestCase):
    def test_ifnt_sysuptime_non_timeticks_is_flagged(self):
        """Ifn't: sysUpTime declared with a syntax other than TimeTicks is refused; the generator exits non-zero with 'sysuptime_timeticks_to_seconds_math refused'."""
        for bad in ("Integer32", "Counter32"):
            with self.subTest(syntax=bad):
                root = _build_xml()
                obj = next(o for o in root.iter("ObjectType") if o.get("name") == "sysUpTime")
                obj.find("Syntax").set("name", bad)
                res, _ = _run_retrofit(root)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("sysuptime_timeticks_to_seconds_math refused", res.stderr)


if __name__ == "__main__":
    unittest.main()
