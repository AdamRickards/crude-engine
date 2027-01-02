"""Tests for computing ATLAS retest sets from two emit directories."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import retest_set


def attr(oid="1.2.3", **extra):
    d = {
        "syntax": "MacAddress",
        "sources": {
            "snmp": {"read": {"oid": oid, "method": "walk"}},
            "mops": {"read": {"table": "t", "field": "f"}},
        },
    }
    d.update(extra)
    return d


class TestRetestSet(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="retest-set-")
        self.addCleanup(self.tmp.cleanup)
        self.before = os.path.join(self.tmp.name, "before")
        self.after = os.path.join(self.tmp.name, "after")
        self.schemas = os.path.join(self.tmp.name, "schemas")
        for p in (self.before, self.after, self.schemas):
            os.mkdir(p)
        self.write(self.schemas, "mac.yaml", {
            "feature": "mac",
            "methods": {"get_mac_address_table": {"type": "dict", "defaults": {"mac": ""}}},
            "attributes": {"mac": {"wire": "address", "source": "bridge"}},
        })

    def write(self, directory, name, data):
        with open(os.path.join(directory, name), "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, sort_keys=False)

    def test_maps_consumers_and_classifies_protocol_changes(self):
        """Claim: a changed wire attribute is listed once per consuming schema feature.method.attr and protocol, classified as correction/format/shape."""
        b = attr()
        a = attr(oid="1.2.4")
        a["sources"]["snmp"]["read"]["value_format"] = "mac"
        a["sources"]["mops"]["read"]["index_field"] = "address"
        self.write(self.before, "bridge.yaml", {"meta": {"v": 1}, "attributes": {"address": b, "unchanged": attr()}})
        self.write(self.after, "bridge.yaml", {"meta": {"v": 2}, "attributes": {"address": a, "unchanged": attr()}})
        out = os.path.join(self.tmp.name, "result.json")
        subprocess.run([
            sys.executable, os.path.join(HERE, "retest_set.py"), self.before, self.after,
            "--rule", "example", "--schemas", self.schemas, "-o", out,
        ], check=True, capture_output=True, text=True)
        with open(out, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(
            {(r["feature"], r["method"], r["attr"], r["protocol"], r["change"], r["source"], r["wire"]) for r in rows},
            {
                ("mac", "get_mac_address_table", "mac", "snmp", "correction", "bridge", "address"),
                ("mac", "get_mac_address_table", "mac", "snmp", "format", "bridge", "address"),
                ("mac", "get_mac_address_table", "mac", "mops", "shape", "bridge", "address"),
            },
        )
        self.assertEqual(retest_set.attribute_count(rows), 1)

    def test_unbound_added_removed_and_shared_changes(self):
        """Claim: added, removed and changed wire attributes with no schema consumer are listed under read_<file> for both snmp and mops."""
        self.write(self.before, "bridge.yaml", {"attributes": {
            "removed": attr(), "changed": attr(type="string"),
        }})
        self.write(self.after, "bridge.yaml", {"attributes": {
            "added": attr(), "changed": attr(type="integer"),
        }})
        rows = retest_set.compute(self.before, self.after, self.schemas)
        self.assertEqual(len(rows), 6)
        self.assertEqual({(r["wire"], r["protocol"], r["change"]) for r in rows}, {
            (w, p, "shape") for w in ("removed", "added", "changed") for p in ("snmp", "mops")
        })
        self.assertTrue(all(r["feature"] == "bridge" and r["method"] == "read_bridge" for r in rows))

    def test_changed_value_map_definition_affects_referencing_attributes(self):
        """Claim: changing a value_maps definition lists the attributes that reference it, for the protocol that references it."""
        a = attr()
        a["sources"]["snmp"]["value_map"] = "m"
        self.write(self.before, "bridge.yaml", {"value_maps": {"m": {"1": 1}}, "attributes": {"address": a}})
        self.write(self.after, "bridge.yaml", {"value_maps": {"m": {"1": True}}, "attributes": {"address": a}})
        rows = retest_set.compute(self.before, self.after, self.schemas)
        self.assertEqual([(r["wire"], r["protocol"], r["change"]) for r in rows], [("address", "snmp", "format")])

    def test_identical_emits_and_missing_directory(self):
        """Ifn't: identical emits give an empty retest set, and a missing emit directory raises ValueError."""
        for d in (self.before, self.after):
            self.write(d, "bridge.yaml", {"attributes": {"address": attr()}})
        self.assertEqual(retest_set.compute(self.before, self.after, self.schemas), [])
        with self.assertRaises(ValueError):
            retest_set.compute(self.before, os.path.join(self.tmp.name, "absent"), self.schemas)

    def test_ifnt_consumer_mapping_malformed_emit_signals_error(self):
        """Ifn't: an emit file whose attributes block is not a mapping stops retest derivation and signals a malformed emit."""
        self.write(self.before, "bridge.yaml", {"attributes": {"address": attr()}})
        with open(os.path.join(self.after, "bridge.yaml"), "w", encoding="utf-8") as fh:
            fh.write("attributes: [address]\n")
        with self.assertRaisesRegex(ValueError, "Malformed emit .*attributes must be a mapping"):
            retest_set.compute(self.before, self.after, self.schemas)

    def test_ifnt_unbound_attribute_not_mapping_signals_error(self):
        """Ifn't: an added or removed wire attribute whose definition is not a mapping stops retest derivation and signals a malformed emit."""
        self.write(self.before, "bridge.yaml", {"attributes": {"removed": attr()}})
        self.write(self.after, "bridge.yaml", {"attributes": {"added": ["not", "a", "mapping"]}})
        with self.assertRaisesRegex(ValueError, "Malformed emit .*attribute added must be a mapping"):
            retest_set.compute(self.before, self.after, self.schemas)

    def test_ifnt_value_maps_not_mapping_signals_error(self):
        """Ifn't: an emit whose value_maps block is not a mapping stops retest derivation and signals a malformed emit."""
        a = attr()
        a["sources"]["snmp"]["value_map"] = "m"
        self.write(self.before, "bridge.yaml", {"value_maps": {"m": {"1": 1}}, "attributes": {"address": a}})
        self.write(self.after, "bridge.yaml", {"value_maps": ["m"], "attributes": {"address": a}})
        with self.assertRaisesRegex(ValueError, "Malformed emit .*value_maps must be a mapping"):
            retest_set.compute(self.before, self.after, self.schemas)

    def test_ifnt_unparsable_emit_signals_error(self):
        """Ifn't: an emit file that is not valid YAML stops retest derivation and signals malformed YAML."""
        self.write(self.before, "bridge.yaml", {"attributes": {"address": attr()}})
        with open(os.path.join(self.after, "bridge.yaml"), "w", encoding="utf-8") as fh:
            fh.write("attributes: [\n")
        with self.assertRaisesRegex(ValueError, "Malformed YAML"):
            retest_set.compute(self.before, self.after, self.schemas)

