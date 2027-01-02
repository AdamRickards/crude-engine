"""Named TC rule: LldpSystemCapabilitiesMap -> list of LLDP-MIB BITS labels.

Offline. Emits a synthetic MIB XML into a TEMP directory; never writes crude_engine/wire.
"""
import importlib.util
import json
import shutil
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


AGG_BITS = {0: "aggCapable", 1: "aggEnabled"}
AGG_OBJECTS = ["lldpXdot3LocLinkAggStatus", "lldpXdot3RemLinkAggStatus"]


def fixture(bits, agg_bits=None, agg_base="BITS"):
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="LLDP-MIB")
    tc = ET.SubElement(d, "TextualConvention", name="LldpSystemCapabilitiesMap")
    syn = ET.SubElement(tc, "Syntax", name="BITS")
    for pos, name in bits.items():
        ET.SubElement(syn, "Enumeration", name=name, value=str(pos))
    pbb = ET.SubElement(d, "TextualConvention", name="IEEE8021PbbIngressEgress")
    psyn = ET.SubElement(pbb, "Syntax", name="BITS")
    ET.SubElement(psyn, "Enumeration", name="ingress", value="0")
    other = ET.SubElement(d, "TextualConvention", name="LldpLinkAggStatusMap")
    osyn = ET.SubElement(other, "Syntax", name=agg_base)
    for pos, name in (AGG_BITS if agg_bits is None else agg_bits).items():
        ET.SubElement(osyn, "Enumeration", name=name, value=str(pos))
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.99999", Parent="", name="testRoot")
    objects = [(n, "LldpSystemCapabilitiesMap") for n in OBJECTS]
    objects.extend((n, "LldpLinkAggStatusMap") for n in AGG_OBJECTS)
    objects.append(("lldpOtherBits", "IEEE8021PbbIngressEgress"))
    for i, (name, syntax) in enumerate(objects, 1):
        o = ET.SubElement(d, "ObjectType", OID=str(i), Parent="testRoot",
                          access="read only", name=name, status="current")
        ET.SubElement(o, "Syntax", name=syntax)
    return root


def emit(bits, agg_bits=None, agg_base="BITS", raw=False):
    with tempfile.TemporaryDirectory(prefix="lldp-tc-test-") as tmp:
        xml = os.path.join(tmp, "mib.xml")
        ET.ElementTree(fixture(bits, agg_bits, agg_base)).write(xml, encoding="utf-8")
        out = os.path.join(tmp, "out")
        os.mkdir(out)
        proc = subprocess.run(
            [sys.executable, GENERATOR, "--isolated", "--outdir", out, "--xml", xml,
             "--overrides", os.path.join(tmp, "none.yaml"),
             "--master", os.path.join(tmp, "none.md")],
            capture_output=True, text=True,
        )
        if raw:
            docs = {}
            for feature in ("lldp", "lldp-ext-dot3"):
                path = os.path.join(out, feature + ".yaml")
                if os.path.exists(path):
                    with open(path, encoding="utf-8") as fh:
                        docs[feature] = yaml.safe_load(fh)
            return proc, docs
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, proc.args, proc.stdout, proc.stderr)
        with open(os.path.join(out, "lldp.yaml"), encoding="utf-8") as fh:
            return yaml.safe_load(fh)


def emitted_attr(docs, name):
    for doc in docs.values():
        if name in (doc.get("attributes") or {}):
            return doc, doc["attributes"][name]
    raise AssertionError(f"{name} not emitted")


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
        """Claim: LldpLinkAggStatusMap is typed list with its MIB named bits, while other TC-BITS (IEEE8021PbbIngressEgress, a name extending LldpSystemCapabilitiesMap) stay string without bit_map."""
        tc = {"syntax": "BITS", "bit_map": dict(AGG_BITS)}
        self.assertEqual(gen.syntax_to_type("LldpLinkAggStatusMap", tc_info=tc), "list")
        for syntax in ("IEEE8021PbbIngressEgress", "LldpSystemCapabilitiesMapExtended"):
            self.assertEqual(gen.syntax_to_type(syntax, tc_info=tc), "string", syntax)
        proc, docs = emit(MIB_BITS, raw=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _, other = emitted_attr(docs, "lldpotherbits")
        self.assertEqual(other["type"], "string")
        self.assertNotIn("bit_map", other)
        self.assertEqual(gen.syntax_to_type("BITS"), "list")
        self.assertEqual(gen.syntax_to_type("VlanId"), "string")

    def test_link_agg_status_emit_uses_mib_bit_labels(self):
        """Claim: each emitted LldpLinkAggStatusMap attribute has type list, an inline bit_map equal to the MIB named bits aggCapable(0), aggEnabled(1), and default []."""
        proc, docs = emit(MIB_BITS, raw=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for name in AGG_OBJECTS:
            doc, attr = emitted_attr(docs, name.lower())
            self.assertEqual(attr["syntax"], "LldpLinkAggStatusMap")
            self.assertEqual(attr["type"], "list", name)
            self.assertEqual({int(k): v for k, v in attr["bit_map"].items()}, AGG_BITS, name)
            feature = doc["feature"]
            self.assertEqual(doc["schemas"][f"read_{feature}"]["defaults"][name.lower()], [], name)

    def test_link_agg_labels_come_from_input_mib(self):
        """Claim: the emitted LldpLinkAggStatusMap bit_map labels are read from the input MIB's BITS definition, not hard-coded."""
        proc, docs = emit(MIB_BITS, agg_bits={0: "firstAgg", 1: "secondAgg"}, raw=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _, attr = emitted_attr(docs, "lldpxdot3remlinkaggstatus")
        self.assertEqual({int(k): v for k, v in attr["bit_map"].items()}, {0: "firstAgg", 1: "secondAgg"})

    def test_floor_fixture_supplies_named_bits(self):
        """Claim: the standards floor fixture passes the catalog's named bits as tc_info, so LldpSystemCapabilitiesMap is typed list without tripping the refusal."""
        sys.path.insert(0, os.path.join(HERE, "..", "..", "tests"))
        try:
            import snmp_standards as std
        finally:
            sys.path.pop(0)
        self.assertEqual(std.generator_schema_type(gen, "LldpSystemCapabilitiesMap"), "list")

    def test_ifnt_malformed_link_agg_status_tc_is_flagged(self):
        """Ifn't: LldpLinkAggStatusMap defined with a non-BITS base, or as BITS with no named bits, is refused with a signalled ValueError."""
        with self.assertRaisesRegex(ValueError, "LldpLinkAggStatusMap rule refused: TC base syntax"):
            gen.syntax_to_type("LldpLinkAggStatusMap", tc_info={"syntax": "OCTET STRING"})
        with self.assertRaisesRegex(ValueError, "LldpLinkAggStatusMap rule refused: BITS definition has no named bits"):
            gen.syntax_to_type("LldpLinkAggStatusMap", tc_info={"syntax": "BITS"})
        proc, _ = emit(MIB_BITS, agg_bits={}, raw=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("LldpLinkAggStatusMap rule refused: BITS definition has no named bits", proc.stderr)

    def test_catalog_agrees_with_fixture(self):
        """Fixture check: the SNMP standards catalog defines LldpSystemCapabilitiesMap as LLDP-MIB BITS with the same bit labels as the test fixture."""
        path = os.path.join(HERE, "..", "..", "tests", "snmp_standards_catalog.json")
        with open(path, encoding="utf-8") as fh:
            tc = json.load(fh)["tcs"]["LldpSystemCapabilitiesMap"]
        self.assertEqual(tc["module"], "LLDP-MIB")
        self.assertEqual(tc["kind"], "bits")
        self.assertEqual(tc["bits"], list(MIB_BITS))

    def test_ratchet_rise_and_live_leftovers_recorded(self):
        """Claim: the recorded ratchet rises for LldpSystemCapabilitiesMap and LldpLinkAggStatusMap are logged as MIB corrections that chain from the #448 baseline to the current baseline, and the live lldp type leftovers are logged as wire_leftover string -> list."""
        base = read_json("baseline.json")
        rises = {r.get("rule"): r for r in base["recorded_rises"]}
        cap = rises["lldp_system_capabilities_map_bits_list"]
        agg = rises["lldp_link_agg_status_map_bits_list"]
        for rise in (cap, agg):
            self.assertEqual(rise["cause"], "MIB correction")
            self.assertTrue(rise["evidence"])
        stacked = cap["stacked_summary"]
        for key in ("total_diff_lines", "total_semantic_diffs"):
            self.assertEqual(stacked["before"][key], base["previous_baseline"]["summary"][key])
            self.assertEqual(stacked["after"][key], agg["before"][key])
            self.assertEqual(agg["after"][key], base["summary"][key])
        kb = read_json("known_bad.json")
        for name in ("lldplocsyscapenabled", "lldplocsyscapsupported", "lldpxdot3loclinkaggstatus"):
            e = [x for x in kb["entries"]
                 if x["attribute"] == name and x["field"] == "type"]
            self.assertEqual(len(e), 1, name)
            self.assertEqual(e[0]["class"], "wire_leftover")
            self.assertEqual((e[0]["live_value"], e[0]["emit_value"]), ("string", "list"))
        rem = [x for x in kb["entries"] if x["attribute"] == "lldpxdot3remlinkaggstatus" and x["field"] == "type"]
        self.assertEqual(rem, [], "remote aggregation status type now matches live list")

    def test_ifnt_unrecorded_ratchet_rise_is_signalled(self):
        """Ifn't: dropping the recorded LldpLinkAggStatusMap rise from the baseline does not hide it; a baseline reset to the #448 counts signals RatchetViolation for the risen diff counts."""
        sys.path.insert(0, RATCHET)
        import check_ratchet
        base = read_json("baseline.json")
        stale = json.loads(json.dumps(base))
        stale["summary"] = base["previous_baseline"]["summary"]
        with tempfile.TemporaryDirectory(prefix="lldp-ratchet-") as tmp:
            check_ratchet.run_isolated_emit(tmp)
            current = check_ratchet.compute_diff_table(tmp)
        with self.assertRaisesRegex(check_ratchet.RatchetViolation, "total_diff_lines rose"):
            check_ratchet.enforce_baseline(current, stale)
        check_ratchet.enforce_baseline(current, base)

    def test_ifnt_malformed_lldp_capabilities_tc_is_flagged(self):
        """Ifn't: LldpSystemCapabilitiesMap defined with a non-BITS base, or as BITS with no named bits, is refused with a signalled ValueError."""
        with self.assertRaises(ValueError) as ctx:
            gen.syntax_to_type("LldpSystemCapabilitiesMap", tc_info={"syntax": "OCTET STRING"})
        self.assertIn("LldpSystemCapabilitiesMap rule refused", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            gen.syntax_to_type("LldpSystemCapabilitiesMap", tc_info={"syntax": "BITS"})
        self.assertIn("no named bits", str(ctx.exception))
        proc, _ = emit({}, raw=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("LldpSystemCapabilitiesMap rule refused: BITS definition has no named bits", proc.stderr)

    def test_wellformed_lldp_capabilities_tc_is_accepted(self):
        """Claim: LldpSystemCapabilitiesMap defined as BITS with its LLDP-MIB named bits is typed list, not refused."""
        tc = {"syntax": "BITS", "bit_map": dict(MIB_BITS)}
        self.assertEqual(gen.syntax_to_type("LldpSystemCapabilitiesMap", tc_info=tc), "list")


if __name__ == "__main__":
    unittest.main()
