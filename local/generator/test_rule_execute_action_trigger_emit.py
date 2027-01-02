"""Unit tests for execute_action_trigger_emit. Offline TEMP emits only."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))


def emit(labels=("other", "flushPortStats"), method_type="execute", override=False,
         textual=False, missing_binding=False, truth=False, raw=False):
    root = ET.Element("MIB-CONTAINER")
    d = ET.SubElement(ET.SubElement(root, "MIB"), "Definition", name="TEST-MIB")
    ET.SubElement(d, "ObjectIdentifier", name="testRoot", OID="1.3.6.1.4.1.999", Parent="")
    for i, name in enumerate(("actionObject", "alternateAction"), 1):
        o = ET.SubElement(d, "ObjectType", name=name, OID=str(i), Parent="testRoot", access="read write")
        tc_name = "TruthValue" if truth else "ActionTC"
        syn = ET.SubElement(o, "Syntax", name=tc_name if (textual or truth) else "INTEGER")
        if textual or truth:
            if i == 1:
                syn = ET.SubElement(ET.SubElement(d, "TextualConvention", name=tc_name),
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
                text = f.read()
                doc = yaml.safe_load(text)
                if raw:
                    return p, text
        return p, doc


def require_generator_success(process):
    """Raise the diagnostic emitted by a generator process that failed."""
    if process.returncode:
        raise ValueError(process.stderr.strip())


def require_no_finding(process, key):
    """Raise the explicit finding signalled for one generated attribute."""
    require_generator_success(process)
    prefix = f"FINDING execute_action_trigger_emit: {key}: "
    for line in process.stderr.splitlines():
        if line.startswith(prefix):
            raise ValueError(line)


class TestExecuteActionTriggerEmit(unittest.TestCase):
    def assert_no_action(self, doc, name):
        attr = doc["attributes"][name]
        self.assertNotIn("trigger", attr)
        for protocol in ("snmp", "mops"):
            self.assertNotIn("value_map", attr["sources"][protocol])
        self.assertNotIn(f"{name}_mib", doc.get("value_maps") or {})

    def test_execute_emits_unique_mib_action_label(self):
        """An INTEGER-enum execute action emits its single action label and the complete MIB value_map on SNMP and MOPS."""
        p, doc = emit()
        self.assertEqual(p.returncode, 0, p.stderr)
        attr = doc["attributes"]["actionobject"]
        self.assertEqual(attr.get("trigger"), "flushPortStats")
        self.assertEqual(doc["value_maps"], {"actionobject_mib": {"1": "other", "2": "flushPortStats"}})
        for protocol in ("snmp", "mops"):
            self.assertEqual(attr["sources"][protocol]["value_map"], "actionobject_mib")
        self.assert_no_action(doc, "alternateaction")

    def test_truthvalue_emits_yaml_boolean_without_map(self):
        """A TruthValue execute action emits the YAML boolean trigger true and no value_map."""
        p, text = emit(labels=("true", "false"), truth=True, raw=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        doc = yaml.safe_load(text)
        self.assertIs(doc["attributes"]["actionobject"].get("trigger"), True)
        self.assertIn("\n    trigger: true\n", text)
        self.assertNotIn("value_maps", doc)
        for protocol in ("snmp", "mops"):
            self.assertNotIn("value_map", doc["attributes"]["actionobject"]["sources"][protocol])
        self.assert_no_action(doc, "alternateaction")

    def test_method_override_and_textual_convention(self):
        """A method-scoped override moves the trigger and its textual-convention enum map to the overridden object."""
        p, doc = emit(labels=("other", "restartNow"), override=True, textual=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        attr = doc["attributes"]["alternateaction"]
        self.assertEqual(attr.get("trigger"), "restartNow")
        self.assertEqual(doc["value_maps"], {"alternateaction_mib": {"1": "other", "2": "restartNow"}})
        for protocol in ("snmp", "mops"):
            self.assertEqual(attr["sources"][protocol]["value_map"], "alternateaction_mib")
        self.assert_no_action(doc, "actionobject")

    def test_ifnt_single_action_label_signals_finding(self):
        """If the action enum has multiple non-'other' labels, the generator signals an ambiguous-enum finding and emits no action."""
        p, doc = emit(labels=("true", "false"), textual=True)
        with self.assertRaisesRegex(ValueError, re.escape("multiple non-'other' MIB enum labels ['true', 'false']")):
            require_no_finding(p, "test.actionobject")
        self.assert_no_action(doc, "actionobject")

    def test_ifnt_method_execute_signals_finding(self):
        """If the schema method is not execute, the generator signals a non-execute finding and emits no enum action or TruthValue trigger."""
        p, doc = emit(method_type="upsert")
        with self.assertRaisesRegex(ValueError, "schema does not mark test.clear_stats as execute"):
            require_no_finding(p, "test.actionobject")
        self.assert_no_action(doc, "actionobject")
        p, doc = emit(labels=("true", "false"), truth=True, method_type="upsert")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assert_no_action(doc, "actionobject")

    def test_ifnt_truthvalue_declares_true_signals_finding(self):
        """If a TruthValue action does not declare the MIB true and false labels, the generator signals a finding and emits no trigger."""
        p, doc = emit(labels=("false",), truth=True)
        with self.assertRaisesRegex(ValueError, "TruthValue does not declare MIB labels true and false"):
            require_no_finding(p, "test.actionobject")
        self.assert_no_action(doc, "actionobject")

    def test_ifnt_execute_field_bound_signals_error(self):
        """If an execute field has no wire binding, generation stops and signals the unbound field."""
        p, _ = emit(missing_binding=True)
        with self.assertRaisesRegex(ValueError, "test.clear_stats field action has no wire and source"):
            require_generator_success(p)


if __name__ == "__main__":
    unittest.main()
