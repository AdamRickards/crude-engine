"""Unit tests for execute_action_trigger_emit. Offline TEMP emits only."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))


def emit(labels=("other", "flushPortStats"), method_type="execute", override=False,
         textual=False, missing_binding=False):
    root = ET.Element("MIB-CONTAINER")
    d = ET.SubElement(ET.SubElement(root, "MIB"), "Definition", name="TEST-MIB")
    ET.SubElement(d, "ObjectIdentifier", name="testRoot", OID="1.3.6.1.4.1.999", Parent="")
    for i, name in enumerate(("actionObject", "alternateAction"), 1):
        o = ET.SubElement(d, "ObjectType", name=name, OID=str(i), Parent="testRoot", access="read write")
        syn = ET.SubElement(o, "Syntax", name="ActionTC" if textual else "INTEGER")
        if textual:
            if i == 1:
                syn = ET.SubElement(ET.SubElement(d, "TextualConvention", name="ActionTC"),
                                    "Syntax", name="INTEGER")
            else:
                continue
        for value, label in enumerate(labels, 1):
            ET.SubElement(syn, "Enumeration", name=label, value=str(value))

    method = {"type": method_type, "fields": ["action"]}
    attr = {"wire": "actionobject", "source": "test"}
    if missing_binding:
        attr.pop("wire")
    if override:
        method["attributes"] = {"action": {"wire": "alternateaction"}}
    schema = {"feature": "test", "attributes": {"action": attr}, "methods": {"clear_stats": method}}
    with tempfile.TemporaryDirectory(prefix="execute-trigger-test-") as tmp:
        gen = os.path.join(tmp, "local", "generator")
        os.makedirs(gen)
        shutil.copy2(os.path.join(HERE, "batch_generate_MIB.py"), gen)
        xml = os.path.join(tmp, "local", "reference", "MOPS", "mops_hios.xml")
        os.makedirs(os.path.dirname(xml))
        ET.ElementTree(root).write(xml, encoding="utf-8")
        schemas = os.path.join(tmp, "crude_engine", "schemas")
        os.makedirs(schemas)
        with open(os.path.join(schemas, "test.yaml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(schema, f)
        out = os.path.join(tmp, "out")
        p = subprocess.run(
            [sys.executable, os.path.join(gen, "batch_generate_MIB.py"), "--isolated", "--outdir", out,
             "--overrides", os.path.join(tmp, "none.yaml"), "--master", os.path.join(tmp, "none.md")],
            capture_output=True, text=True)
        doc = None
        if p.returncode == 0:
            with open(os.path.join(out, "test.yaml"), encoding="utf-8") as f:
                doc = yaml.safe_load(f)
        return p, doc


class TestExecuteActionTriggerEmit(unittest.TestCase):
    def test_execute_emits_unique_mib_action_label(self):
        """An execute method's action attribute emits the single non-'other' label from its MIB enum."""
        p, doc = emit()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(doc["attributes"]["actionobject"].get("trigger"), "flushPortStats")
        self.assertNotIn("trigger", doc["attributes"]["alternateaction"])

    def test_method_override_and_textual_convention(self):
        """A method-scoped override moves the trigger to the overridden object and takes its label from the MIB textual convention."""
        p, doc = emit(labels=("other", "restartNow"), override=True, textual=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(doc["attributes"]["alternateaction"].get("trigger"), "restartNow")
        self.assertNotIn("trigger", doc["attributes"]["actionobject"])

    def test_ifnt_single_action_label_reports_no_trigger(self):
        """If the action enum has multiple non-'other' labels, the generator emits no trigger and reports the ambiguous labels."""
        p, doc = emit(labels=("true", "false"), textual=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("trigger", doc["attributes"]["actionobject"])
        self.assertIn("no trigger emitted", p.stderr)
        self.assertIn("multiple non-'other' MIB enum labels ['true', 'false']", p.stderr)

    def test_ifnt_method_execute_reports_no_trigger(self):
        """If the schema method is not execute, the generator emits no trigger and reports that the method is not execute."""
        p, doc = emit(method_type="upsert")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("trigger", doc["attributes"]["actionobject"])
        self.assertIn("schema does not mark test.clear_stats as execute", p.stderr)

    def test_ifnt_execute_field_bound_signals_error(self):
        """If an execute field has no wire binding, generation stops and signals the unbound field."""
        p, _ = emit(missing_binding=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("test.clear_stats field action has no wire and source", p.stderr)


if __name__ == "__main__":
    unittest.main()
