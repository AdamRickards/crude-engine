"""Named TC rule: LldpSystemCapabilitiesMap -> list of LLDP-MIB BITS labels.

Offline. Emits a synthetic MIB XML into a TEMP directory; never writes crude_engine/wire.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
GENERATOR = os.path.join(HERE, "batch_generate_MIB.py")
RATCHET = os.path.join(HERE, "ratchet")
spec = importlib.util.spec_from_file_location("batch_generate_MIB", GENERATOR)
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

MIB_BITS = {
    0: "other",
    1: "repeater",
    2: "bridge",
    3: "wlanAccessPoint",
    4: "router",
    5: "telephone",
    6: "docsisCableDevice",
    7: "stationOnly",
}
OBJECTS = [
    "lldpLocSysCapSupported",
    "lldpLocSysCapEnabled",
    "lldpRemSysCapSupported",
    "lldpRemSysCapEnabled",
]


def fixture(bits):
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="LLDP-MIB")
    tc = ET.SubElement(d, "TextualConvention", name="LldpSystemCapabilitiesMap")
    syn = ET.SubElement(tc, "Syntax", name="BITS")
    for pos, name in bits.items():
        ET.SubElement(syn, "Enumeration", name=name, value=str(pos))
    other = ET.SubElement(d, "TextualConvention", name="LldpLinkAggStatusMap")
    osyn = ET.SubElement(other, "Syntax", name="BITS")
    ET.SubElement(osyn, "Enumeration", name="aggCapable", value="0")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.99999", Parent="", name="testRoot")
    objects = [(n, "LldpSystemCapabilitiesMap") for n in OBJECTS]
    objects.append(("lldpOtherBits", "LldpLinkAggStatusMap"))
    for i, (name, syntax) in enumerate(objects, 1):
        o = ET.SubElement(d, "ObjectType", OID=str(i), Parent="testRoot",
                          access="read only", name=name, status="current")
        ET.SubElement(o, "Syntax", name=syntax)
    return root


def emit(bits):
    with tempfile.TemporaryDirectory(prefix="lldp-tc-test-") as tmp:
        xml = os.path.join(tmp, "mib.xml")
        ET.ElementTree(fixture(bits)).write(xml, encoding="utf-8")
        out = os.path.join(tmp, "out")
        os.mkdir(out)
        subprocess.run(
            [sys.executable, GENERATOR, "--isolated", "--outdir", out, "--xml", xml,
             "--overrides", os.path.join(tmp, "none.yaml"),
             "--master", os.path.join(tmp, "none.md")],
            check=True, capture_output=True, text=True,
        )
        with open(os.path.join(out, "lldp.yaml"), encoding="utf-8") as fh:
            return yaml.safe_load(fh)


def read_json(name):
    with open(os.path.join(RATCHET, name), encoding="utf-8") as fh:
        return json.load(fh)


class TestLldpSystemCapabilitiesMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = emit(MIB_BITS)

    def test_exact_tc_is_list(self):
        """Claim: syntax_to_type("LldpSystemCapabilitiesMap") returns "list" (with or without tc_info), and the list default is []."""
        tc = {"syntax": "BITS", "bit_map": dict(MIB_BITS)}
        self.assertEqual(gen.syntax_to_type("LldpSystemCapabilitiesMap", tc_info=tc), "list")
        self.assertEqual(gen.syntax_to_type("LldpSystemCapabilitiesMap"), "list")
        self.assertEqual(gen.get_default_for_type("list"), [])

    def test_emit_uses_mib_bit_labels(self):
        """Claim: each emitted LldpSystemCapabilitiesMap attribute has type list, bit_map equal to the LLDP-MIB BITS labels, and default []."""
        defaults = self.doc["schemas"]["read_lldp"]["defaults"]
        for name in OBJECTS:
            key = name.lower()
            attr = self.doc["attributes"][key]
            self.assertEqual(attr["syntax"], "LldpSystemCapabilitiesMap")
            self.assertEqual(attr["type"], "list", key)
            self.assertEqual(attr["bit_map"], MIB_BITS, key)
            self.assertEqual(defaults[key], [], key)

    def test_labels_come_from_input_mib(self):
        """Claim: the emitted bit_map labels are read from the input MIB's BITS definition, not hard-coded."""
        doc = emit({0: "firstLabel", 2: "otherLabel"})
        attr = doc["attributes"]["lldplocsyscapenabled"]
        self.assertEqual(attr["bit_map"], {0: "firstLabel", 2: "otherLabel"})

    def test_other_tc_bits_unchanged(self):
        """Guard: the rule does not fire on other TC-BITS (LldpLinkAggStatusMap, IEEE8021PbbIngressEgress, a name extending LldpSystemCapabilitiesMap); they stay string without bit_map."""
        tc = {"syntax": "BITS", "bit_map": {0: "aggCapable"}}
        for syntax in ("LldpLinkAggStatusMap", "IEEE8021PbbIngressEgress",
                       "LldpSystemCapabilitiesMapExtended"):
            self.assertEqual(gen.syntax_to_type(syntax, tc_info=tc), "string", syntax)
        other = self.doc["attributes"]["lldpotherbits"]
        self.assertEqual(other["type"], "string")
        self.assertNotIn("bit_map", other)
        self.assertEqual(gen.syntax_to_type("BITS"), "list")
        self.assertEqual(gen.syntax_to_type("VlanId"), "string")

    def test_catalog_agrees_with_fixture(self):
        """Fixture check: the SNMP standards catalog defines LldpSystemCapabilitiesMap as LLDP-MIB BITS with the same bit labels as the test fixture."""
        path = os.path.join(HERE, "..", "..", "tests", "snmp_standards_catalog.json")
        with open(path, encoding="utf-8") as fh:
            tc = json.load(fh)["tcs"]["LldpSystemCapabilitiesMap"]
        self.assertEqual(tc["module"], "LLDP-MIB")
        self.assertEqual(tc["kind"], "bits")
        self.assertEqual(tc["bits"], list(MIB_BITS))

    def test_ratchet_rise_and_live_leftovers_recorded(self):
        """Claim: the recorded ratchet rise for this rule is logged as a MIB correction from the previous baseline, and the live lldp type leftovers are logged as wire_leftover string -> list."""
        base = read_json("baseline.json")
        rise = next(r for r in base["recorded_rises"]
                    if r.get("rule") == "lldp_system_capabilities_map_bits_list")
        self.assertEqual(rise["cause"], "MIB correction")
        self.assertTrue(rise["evidence"])
        for key in ("total_diff_lines", "total_semantic_diffs"):
            self.assertEqual(rise["summary"][key][0], base["previous_baseline"]["summary"][key])
            self.assertEqual(rise["summary"][key][1], base["summary"][key])
        kb = read_json("known_bad.json")
        for name in ("lldplocsyscapenabled", "lldplocsyscapsupported"):
            e = [x for x in kb["entries"]
                 if x["file"] == "lldp.yaml" and x["attribute"] == name and x["field"] == "type"]
            self.assertEqual(len(e), 1, name)
            self.assertEqual(e[0]["class"], "wire_leftover")
            self.assertEqual((e[0]["live_value"], e[0]["emit_value"]), ("string", "list"))

    def test_ifnt_malformed_lldp_capabilities_tc_is_flagged(self):
        """Ifn't: LldpSystemCapabilitiesMap defined with a non-BITS base, or as BITS with no named bits, is refused with a signalled ValueError."""
        with self.assertRaises(ValueError) as ctx:
            gen.syntax_to_type("LldpSystemCapabilitiesMap", tc_info={"syntax": "OCTET STRING"})
        self.assertIn("LldpSystemCapabilitiesMap rule refused", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            gen.syntax_to_type("LldpSystemCapabilitiesMap", tc_info={"syntax": "BITS"})
        self.assertIn("no named bits", str(ctx.exception))

    def test_wellformed_lldp_capabilities_tc_is_accepted(self):
        """Claim: LldpSystemCapabilitiesMap defined as BITS with its LLDP-MIB named bits is typed list, not refused."""
        tc = {"syntax": "BITS", "bit_map": dict(MIB_BITS)}
        self.assertEqual(gen.syntax_to_type("LldpSystemCapabilitiesMap", tc_info=tc), "list")


if __name__ == "__main__":
    unittest.main()
