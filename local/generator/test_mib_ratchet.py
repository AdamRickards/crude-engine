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
        violations = check_ratchet.check_against_baseline(self.current, self.baseline)
        self.assertEqual(violations, [], f"Ratchet violations: {violations}")

    def test_ratchet_fails_when_diff_lines_rise(self):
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
        worse = copy.deepcopy(self.baseline)
        worse["summary"]["identical_files"] -= 1
        worse["summary"]["extra_in_emit_count"] += 1
        violations = check_ratchet.check_against_baseline(worse, self.baseline)
        self.assertTrue(any("identical_files dropped" in v for v in violations))
        self.assertTrue(any("extra_in_emit_count rose" in v for v in violations))

    def test_known_bad_inventory_integrity(self):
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


    def test_pending_adam_rename_decisions(self):
        kb_path = os.path.join(RATCHET_DIR, "known_bad.json")
        with open(kb_path, "r", encoding="utf-8") as fh:
            kb = json.load(fh)
        dec = kb["pending_adam_rename_decisions"]
        b = dec["b_named_rules"]
        self.assertEqual(len(b), 7)
        names = [x["rule"] for x in b]
        self.assertEqual(len(set(names)), 7, "each (b) attribute needs its own named rule")
        for x in b:
            self.assertEqual(x["status"], "pending_adam")
            self.assertTrue(x["reason"])
            self.assertTrue(x["evidence"])
            self.assertEqual(x["default_if_no_rule"], "MIB label")
        a = dec["a_default_mib_label"]
        self.assertEqual(len(a), 8)
        for x in a:
            self.assertEqual(x["status"], "pending_adam")
            self.assertEqual(x["default"], "MIB label")
        self.assertEqual([x["status"] for x in dec["undecided"]], ["undecided"])
        self.assertEqual(dec["undecided"][0]["wire"], "hm2agentswitchkeepalivestate")


if __name__ == "__main__":
    unittest.main()
