"""Unit tests for mib_index_enum_label_index_map. Offline TEMP emits only."""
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


def emit(labels=(("link-flap", "1"), ("arp-rate", "5")),
         filter_value="arp-rate", syntax="INTEGER", indexes=("reasonIndex",)):
    root = ET.Element("MIB-CONTAINER")
    d = ET.SubElement(ET.SubElement(root, "MIB"), "Definition", name="TEST-MIB")
    ET.SubElement(d, "ObjectIdentifier", name="testRoot", OID="1.3.6.1.4.1.999", Parent="")

    def obj(name, oid, parent, syn, access="read only"):
        o = ET.SubElement(d, "ObjectType", name=name, OID=str(oid), Parent=parent, access=access)
        s = ET.SubElement(o, "Syntax", name=syn)
        return o, s

    entry, _ = obj("reasonEntry", 1, "testRoot", "ReasonEntry", "not accessible")
    ix = ET.SubElement(entry, "Index")
    for n in indexes:
        ET.SubElement(ix, "Value", name=n)
    _, index_syntax = obj("reasonIndex", 1, "reasonEntry", syntax, "not accessible")
    if syntax == "ReasonTC":
        tc = ET.SubElement(d, "TextualConvention", name="ReasonTC")
        index_syntax = ET.SubElement(tc, "Syntax", name="INTEGER")
    for label, value in labels:
        ET.SubElement(index_syntax, "Enumeration", name=label, value=value)
    obj("otherIndex", 2, "reasonEntry", "Integer32", "not accessible")
    _, value_syntax = obj("reasonOperation", 3, "reasonEntry", "INTEGER", "read write")
    ET.SubElement(value_syntax, "Enumeration", name="off", value="0")
    ET.SubElement(value_syntax, "Enumeration", name="on", value="1")
    obj("reasonCategory", 4, "reasonEntry", "OCTET STRING")

    with tempfile.TemporaryDirectory(prefix="index-map-test-") as tmp:
        gen = os.path.join(tmp, "local", "generator")
        os.makedirs(gen)
        shutil.copy2(os.path.join(HERE, "batch_generate_MIB.py"), gen)
        xml = os.path.join(tmp, "local", "reference", "MOPS", "mops_hios.xml")
        os.makedirs(os.path.dirname(xml))
        ET.ElementTree(root).write(xml, encoding="utf-8")
        schemas = os.path.join(tmp, "crude_engine", "schemas")
        os.makedirs(schemas)
        decl = {"wire": "reasonoperation", "source": "test"}
        if filter_value is not None:
            decl["index_filter"] = filter_value
        with open(os.path.join(schemas, "test.yaml"), "w", encoding="utf-8") as f:
            yaml.safe_dump({"feature": "test", "attributes": {"selected": decl}}, f)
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


def require_generator_success(process):
    """Raise the diagnostic emitted by a generator process that failed."""
    if process.returncode:
        raise ValueError(process.stderr.strip())


class TestMibIndexEnumLabelIndexMap(unittest.TestCase):
    def test_emits_mib_index_labels_for_snmp_and_mops(self):
        """A schema-filtered attribute maps both SNMP and MOPS keys using the MIB index enum, not the column's own enum."""
        p, doc = emit()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(doc.get("value_maps"), {"reasonindex_mib": {"1": "link-flap", "5": "arp-rate"}})
        for protocol in ("snmp", "mops"):
            self.assertEqual(doc["attributes"]["reasonoperation"]["sources"][protocol]["index_map"], "reasonindex_mib")
            self.assertNotIn("index_map", doc["attributes"]["reasoncategory"]["sources"][protocol])

    def test_reads_index_enum_from_textual_convention(self):
        """Changing the MIB index textual convention changes the emitted index labels to match it."""
        p, doc = emit(labels=(("customFailure", "7"), ("otherFailure", "9")),
                      filter_value="customFailure", syntax="ReasonTC")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(doc.get("value_maps"), {"reasonindex_mib": {"7": "customFailure", "9": "otherFailure"}})

    def test_ifnt_filter_is_mib_label_signals_error(self):
        """If a schema index filter is not a label of the MIB index enum, generation stops and signals the invalid filter."""
        p, _ = emit(filter_value="unknown-reason")
        with self.assertRaisesRegex(ValueError, re.escape("filter 'unknown-reason' is not a label of MIB index reasonIndex")):
            require_generator_success(p)

    def test_ifnt_single_enum_index_signals_error(self):
        """If a schema label filter refers to a compound index, generation stops and signals that one MIB index is required."""
        p, _ = emit(indexes=("reasonIndex", "otherIndex"))
        with self.assertRaisesRegex(ValueError, re.escape("must have one MIB index for label filters")):
            require_generator_success(p)


if __name__ == "__main__":
    unittest.main()
