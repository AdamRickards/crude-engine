"""Tests for the MIB generator emit-vs-live diff ratchet and known-bad inventory.

Runs offline using an isolated TEMP outdir. Never writes to crude_engine/wire.

Usage:
    python3 -m unittest local/generator/test_mib_ratchet.py -v
"""
import copy
import json
import os
import sys
import tempfile
import unittest

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RATCHET_DIR = os.path.join(BASE_DIR, "ratchet")
if RATCHET_DIR not in sys.path:
    sys.path.insert(0, RATCHET_DIR)

import check_ratchet  # noqa: E402


class TestMibRatchet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(check_ratchet.DEFAULT_BASELINE, "r", encoding="utf-8") as fh:
            cls.baseline = json.load(fh)
        with tempfile.TemporaryDirectory(prefix="mib-ratchet-test-") as tmpdir:
            check_ratchet.run_isolated_emit(tmpdir)
            cls.current = check_ratchet.compute_diff_table(tmpdir)

    def test_live_emit_passes_ratchet(self):
        """Claim: a fresh isolated emit of the current generator passes the ratchet against baseline.json with no violations."""
        violations = check_ratchet.check_against_baseline(self.current, self.baseline)
        self.assertEqual(violations, [], f"Ratchet violations: {violations}")

    def test_ratchet_fails_when_diff_lines_rise(self):
        """Ifn't: a baseline whose diff_lines are lower than the emit is flagged with the signalled violations 'total_diff_lines rose' and '<file>: diff_lines rose'."""
        worse = copy.deepcopy(self.baseline)
        first_diff = next(
            fname for fname, info in worse["files"].items() if info["status"] == "diff"
        )
        worse["files"][first_diff]["diff_lines"] += 1
        worse["summary"]["total_diff_lines"] += 1
        violations = check_ratchet.check_against_baseline(worse, self.baseline)
        self.assertTrue(any("total_diff_lines rose" in v for v in violations))
        self.assertTrue(any(f"{first_diff}: diff_lines rose" in v for v in violations))

    def test_ratchet_fails_when_identical_drops_or_extra_rises(self):
        """Ifn't: a baseline with more identical files or fewer extra files than the emit is flagged with the signalled violations 'identical_files dropped' and 'extra_in_emit_count rose'."""
        worse = copy.deepcopy(self.baseline)
        worse["summary"]["identical_files"] -= 1
        worse["summary"]["extra_in_emit_count"] += 1
        violations = check_ratchet.check_against_baseline(worse, self.baseline)
        self.assertTrue(any("identical_files dropped" in v for v in violations))
        self.assertTrue(any("extra_in_emit_count rose" in v for v in violations))

    def test_known_bad_inventory_integrity(self):
        """Claim: every known_bad entry has a valid class, file, attribute, why and evidence, and the summary counts match the entries."""
        kb_path = os.path.join(RATCHET_DIR, "known_bad.json")
        with open(kb_path, "r", encoding="utf-8") as fh:
            kb = json.load(fh)
        valid_classes = {"generator_rule", "wire_leftover", "exception"}
        self.assertGreater(len(kb["entries"]), 0)
        for entry in kb["entries"]:
            self.assertIn(entry["class"], valid_classes)
            self.assertTrue(entry["file"])
            self.assertTrue(entry["attribute"])
            self.assertTrue(entry["why"])
            self.assertTrue(entry["evidence"])
            if entry["class"] == "generator_rule":
                self.assertTrue(entry.get("proposed_rule"))
        # Summary counts match entries
        counts = {}
        for entry in kb["entries"]:
            counts[entry["class"]] = counts.get(entry["class"], 0) + 1
        self.assertEqual(kb["summary"]["total_entries"], len(kb["entries"]))
        self.assertEqual(kb["summary"]["by_class"], counts)


    def test_mib_names_are_authoritative(self):
        """Claim: the known_bad inventory classifies MIB enum labels as authoritative, with differing live values as wire_leftover and no pending decisions."""
        kb_path = os.path.join(RATCHET_DIR, "known_bad.json")
        with open(kb_path, "r", encoding="utf-8") as fh:
            kb = json.load(fh)
        self.assertNotIn("pending_adam", json.dumps(kb))
        dec = kb["mib_name_classifications"]
        a = dec["a_mib_enum_label"]
        b = dec["b_mib_enum_label"]
        self.assertEqual(len(a), 8)
        self.assertEqual(len(b), 7)
        entries = {(e["file"], e["attribute"], e["field"]): e for e in kb["entries"]}

        def check(x, rule, expected):
            w = x["wire"]
            self.assertEqual(x["generator_rule"], rule)
            self.assertEqual(x["generator_output"], expected)
            for protocol in ("mops", "snmp"):
                e = entries[(x["file"], w, f"sources.{protocol}.value_map")]
                self.assertEqual(e["class"], "generator_rule")
                self.assertEqual(e["proposed_rule"], rule)
            for d in x["diff_values"]:
                if d["kind"] != "differing_live_value":
                    continue
                e = entries[(x["file"], w, f"value_maps.{w}_mib.{d['code']}")]
                self.assertEqual(e["class"], "wire_leftover")
                self.assertEqual(e["live_value"], d["live"])
                self.assertEqual(e["correct_value"], expected.get(d["code"], "__MISSING__"))
                self.assertNotEqual(e["live_value"], e["correct_value"])
                self.assertEqual(e["generator_output_rule"], rule)

        for x in a + b:
            self.assertTrue(x["mib_labels"])
            check(x, "mib_enum_label_value_map", x["mib_labels"])
        loop = dec["loop_enabled"]
        self.assertEqual(loop["wire"], "hm2agentswitchkeepalivestate")
        self.assertEqual(loop["mib_labels"], {"1": "enable", "2": "disable"})
        check(loop, "two_value_enum_to_bool", {"1": True, "2": False})

        added = [e for e in kb["entries"] if "correct_value" in e]
        self.assertTrue(all(e["class"] == "wire_leftover" for e in added))
        self.assertEqual(len(added), dec["summary"]["added_wire_leftover_entries"])

        for bit, live, correct in ((3, "wlan-access-point", "wlanAccessPoint"),
                                   (7, "station", "stationOnly")):
            e = entries[("lldp.yaml", "lldp_capabilities", f"value_maps.lldp_capabilities.{bit}")]
            self.assertEqual(e["class"], "wire_leftover")
            self.assertEqual((e["live_value"], e["correct_value"]), (live, correct))

        rules = {}
        for e in kb["entries"]:
            if e["class"] == "generator_rule":
                rules[e["proposed_rule"]] = rules.get(e["proposed_rule"], 0) + 1
        self.assertEqual(kb["summary"]["generator_rule_candidates"], rules)

        doc = os.path.join(BASE_DIR, "..", "..", "docs", "WIRE_SPEC.md")
        with open(doc, "r", encoding="utf-8") as fh:
            self.assertIn(
                "A taste rename is allowed only as a named rule that Adam names explicitly; none exist today.",
                fh.read().splitlines(),
            )

    def test_ifnt_emit_into_live_wire_is_refused(self):
        """Ifn't: the ratchet refuses to emit into crude_engine/wire with a signalled ValueError."""
        live = os.path.join(BASE_DIR, "..", "..", "crude_engine", "wire")
        with self.assertRaises(ValueError) as ctx:
            check_ratchet.run_isolated_emit(live)
        self.assertIn("Refusing to emit into crude_engine/wire", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
