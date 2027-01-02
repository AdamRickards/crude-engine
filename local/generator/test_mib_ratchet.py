"""Tests for the MIB generator emit-vs-live diff ratchet and known-bad inventory.

Runs offline using an isolated TEMP outdir. Never writes to crude_engine/wire.

Usage:
    python3 -m unittest local/generator/test_mib_ratchet.py -v
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

import yaml

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RATCHET_DIR = os.path.join(BASE_DIR, "ratchet")
if RATCHET_DIR not in sys.path:
    sys.path.insert(0, RATCHET_DIR)

import check_ratchet  # noqa: E402

KNOWN_BAD = os.path.join(RATCHET_DIR, "known_bad.json")


def load_known_bad():
    with open(KNOWN_BAD, "r", encoding="utf-8") as fh:
        return json.load(fh)


class TestMibRatchet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(check_ratchet.DEFAULT_BASELINE, "r", encoding="utf-8") as fh:
            cls.baseline = json.load(fh)
        cls.emit_tmp = tempfile.TemporaryDirectory(prefix="mib-ratchet-test-")
        check_ratchet.run_isolated_emit(cls.emit_tmp.name)
        cls.current = check_ratchet.compute_diff_table(cls.emit_tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.emit_tmp.cleanup()

    def unexplained_emit(self):
        """Copy the fresh emit and change one attribute the baseline already matches."""
        tmp = tempfile.TemporaryDirectory(prefix="mib-ratchet-unexplained-")
        self.addCleanup(tmp.cleanup)
        dest = os.path.join(tmp.name, "emit")
        shutil.copytree(self.emit_tmp.name, dest)
        for fname, info in sorted(self.baseline["files"].items()):
            if info["status"] != "identical":
                continue
            path = os.path.join(dest, fname)
            with open(path, encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
            attrs = doc.get("attributes") or {}
            if not attrs:
                continue
            name = sorted(attrs)[0]
            attrs[name]["access"] = "unexplained-" + str(attrs[name].get("access"))
            with open(path, "w", encoding="utf-8") as fh:
                yaml.safe_dump(doc, fh, sort_keys=False)
            return check_ratchet.compute_diff_table(dest), fname
        raise AssertionError("no identical baseline file to perturb")

    def test_live_emit_passes_ratchet(self):
        """Claim: a fresh isolated emit passes the ratchet with no signalled violation, while an unexplained change injected into that emit is signalled as a RatchetViolation."""
        self.assertIsNone(check_ratchet.enforce_baseline(self.current, self.baseline))
        current, fname = self.unexplained_emit()
        with self.assertRaisesRegex(check_ratchet.RatchetViolation, f"{fname}: diff_lines rose"):
            check_ratchet.enforce_baseline(current, self.baseline)

    def test_ifnt_unexplained_emit_diff_is_signalled(self):
        """Ifn't: an unexplained change injected into an otherwise identical emitted file is signalled as a RatchetViolation."""
        current, fname = self.unexplained_emit()
        with self.assertRaisesRegex(check_ratchet.RatchetViolation, f"{fname}: diff_lines rose"):
            check_ratchet.enforce_baseline(current, self.baseline)

    def test_ratchet_fails_when_diff_lines_rise(self):
        """Ifn't: a baseline whose diff_lines are lower than the emit signals RatchetViolation naming 'total_diff_lines rose' and '<file>: diff_lines rose'."""
        worse = copy.deepcopy(self.baseline)
        first_diff = next(
            fname for fname, info in worse["files"].items() if info["status"] == "diff"
        )
        worse["files"][first_diff]["diff_lines"] -= 1
        worse["summary"]["total_diff_lines"] -= 1
        with self.assertRaises(check_ratchet.RatchetViolation) as ctx:
            check_ratchet.enforce_baseline(self.current, worse)
        self.assertIn("total_diff_lines rose", str(ctx.exception))
        self.assertIn(f"{first_diff}: diff_lines rose", str(ctx.exception))

    def test_ratchet_fails_when_identical_drops_or_extra_rises(self):
        """Ifn't: a baseline with more identical files or fewer extra files than the emit signals RatchetViolation naming 'identical_files dropped' and 'extra_in_emit_count rose'."""
        worse = copy.deepcopy(self.baseline)
        worse["summary"]["identical_files"] += 1
        worse["summary"]["extra_in_emit_count"] -= 1
        with self.assertRaises(check_ratchet.RatchetViolation) as ctx:
            check_ratchet.enforce_baseline(self.current, worse)
        self.assertIn("identical_files dropped", str(ctx.exception))
        self.assertIn("extra_in_emit_count rose", str(ctx.exception))

    def test_known_bad_inventory_integrity(self):
        """Claim: the known_bad inventory passes validation, and an added entry with an unknown class is signalled as unclassified with a ValueError."""
        self.assertIsNone(check_ratchet.validate_known_bad(load_known_bad()))
        kb = load_known_bad()
        bad = copy.deepcopy(kb["entries"][0])
        bad["class"] = "unclassified"
        kb["entries"].append(bad)
        with self.assertRaisesRegex(ValueError, "is unclassified: class 'unclassified'"):
            check_ratchet.validate_known_bad(kb)

    def test_ifnt_unclassified_known_bad_entry_is_signalled(self):
        """Ifn't: a known_bad entry whose class is not generator_rule, wire_leftover or exception is signalled as unclassified with a ValueError."""
        kb = load_known_bad()
        bad = copy.deepcopy(kb["entries"][0])
        bad["class"] = "unclassified"
        kb["entries"].append(bad)
        with self.assertRaisesRegex(ValueError, "is unclassified: class 'unclassified'"):
            check_ratchet.validate_known_bad(kb)
        kb = load_known_bad()
        kb["entries"][0]["evidence"] = ""
        with self.assertRaisesRegex(ValueError, "has no evidence"):
            check_ratchet.validate_known_bad(kb)

    def test_mib_names_are_authoritative(self):
        """Claim: the known_bad inventory classifies MIB enum labels as authoritative, with differing live values as wire_leftover and no pending decisions."""
        kb = load_known_bad()
        check_ratchet.validate_known_bad(kb)
        reclassified = copy.deepcopy(kb)
        next(e for e in reclassified["entries"]
             if e["file"] == "lldp.yaml" and e["attribute"] == "lldp_capabilities"
             and e["field"] == "value_maps.lldp_capabilities.3")["class"] = "accepted_live_name"
        with self.assertRaisesRegex(ValueError, "is unclassified: class 'accepted_live_name'"):
            check_ratchet.validate_known_bad(reclassified)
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

    def test_ifnt_mib_label_leftover_reclassified_is_signalled(self):
        """Ifn't: a recorded MIB-label wire_leftover whose class is changed to an unknown class is signalled as unclassified with a ValueError."""
        kb = load_known_bad()
        target = next(e for e in kb["entries"]
                      if e["file"] == "lldp.yaml" and e["attribute"] == "lldp_capabilities"
                      and e["field"] == "value_maps.lldp_capabilities.3")
        target["class"] = "accepted_live_name"
        with self.assertRaisesRegex(ValueError, "is unclassified: class 'accepted_live_name'"):
            check_ratchet.validate_known_bad(kb)

    def test_ifnt_emit_into_live_wire_is_refused(self):
        """Ifn't: the ratchet refuses to emit into crude_engine/wire with a signalled ValueError."""
        live = os.path.join(BASE_DIR, "..", "..", "crude_engine", "wire")
        with self.assertRaises(ValueError) as ctx:
            check_ratchet.run_isolated_emit(live)
        self.assertIn("Refusing to emit into crude_engine/wire", str(ctx.exception))

    def test_ifnt_checker_command_signals_rise_with_exit_status(self):
        """Ifn't: the checker command exits non-zero and prints 'RATCHET FAIL' with 'total_diff_lines rose' when the baseline is lower than the emit."""
        import subprocess
        worse = copy.deepcopy(self.baseline)
        worse["summary"]["total_diff_lines"] -= 1
        with tempfile.TemporaryDirectory(prefix="mib-ratchet-cli-") as tmp:
            path = os.path.join(tmp, "baseline.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(worse, fh)
            proc = subprocess.run(
                [sys.executable, os.path.join(RATCHET_DIR, "check_ratchet.py"),
                 "--baseline", path, "--emit-dir", self.emit_tmp.name],
                capture_output=True, text=True)
        if proc.returncode == 0:
            raise AssertionError("checker command accepted a risen diff count")
        self.assertIn("RATCHET FAIL", proc.stderr)
        self.assertIn("total_diff_lines rose", proc.stderr)


if __name__ == "__main__":
    unittest.main()
