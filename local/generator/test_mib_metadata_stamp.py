"""Tests for MIB emitter metadata stamp (generator version + source sha256).

Runs offline in an isolated TEMP outdir. Never writes to crude_engine/wire.

Usage:
    python3 -m unittest local/generator/test_mib_metadata_stamp.py -v
"""
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
import yaml

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(BASE_DIR, "..", ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import batch_generate_MIB  # noqa: E402


def _sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class TestMibMetadataStamp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory(prefix="mib-stamp-test-")
        res = subprocess.run(
            [
                sys.executable,
                os.path.join(BASE_DIR, "batch_generate_MIB.py"),
                "--isolated",
                "--outdir",
                cls.tmpdir.name,
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"emit failed: {res.stdout}\n{res.stderr}")
        cls.xml_sha = _sha256(os.path.join(REPO_ROOT, "local/reference/MOPS/mops_hios.xml"))

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def test_all_feature_emits_carry_meta_stamp(self):
        checked = 0
        for fname in sorted(os.listdir(self.tmpdir.name)):
            if not fname.endswith(".yaml") or fname == "context-sources.yaml":
                continue
            with open(os.path.join(self.tmpdir.name, fname), encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
            self.assertIn("meta", doc, f"{fname} missing meta block")
            meta = doc["meta"]
            self.assertEqual(meta["generator"], "batch_generate_MIB.py")
            self.assertEqual(meta["generator_version"], batch_generate_MIB.VERSION)
            self.assertEqual(meta["source_file"], "local/reference/MOPS/mops_hios.xml")
            self.assertEqual(meta["source_sha256"], self.xml_sha)
            self.assertTrue(meta["mib_sources"], f"{fname} has empty mib_sources")
            checked += 1
        self.assertGreaterEqual(checked, 100)

    def test_devmgmt_includes_mib_file_sha256(self):
        with open(os.path.join(self.tmpdir.name, "devmgmt.yaml"), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        mibs = {m["mib"]: m for m in doc["meta"]["mib_sources"]}
        self.assertIn("HM2-DEVMGMT-MIB", mibs)
        entry = mibs["HM2-DEVMGMT-MIB"]
        self.assertEqual(entry["source_file"], "local/reference/MIBs/HM2-DEVMGMT-MIB.mib")
        expected = _sha256(os.path.join(REPO_ROOT, "local/reference/MIBs/HM2-DEVMGMT-MIB.mib"))
        self.assertEqual(entry["source_sha256"], expected)


if __name__ == "__main__":
    unittest.main()
