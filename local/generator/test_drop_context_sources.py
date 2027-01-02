"""Unit test: MIB generator does not emit dead context-sources.yaml.

Engine context maps point at real generated wire files (crude_engine/engine/context_maps.yaml).

Usage:
    python3 -m unittest local/generator/test_drop_context_sources.py -v
"""
import os
import subprocess
import sys
import tempfile
import unittest

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(BASE_DIR, "..", ".."))


class TestDropContextSources(unittest.TestCase):
    def test_isolated_emit_omits_context_sources(self):
        with tempfile.TemporaryDirectory(prefix="mib-drop-ctx-") as tmpdir:
            res = subprocess.run(
                [
                    sys.executable,
                    os.path.join(BASE_DIR, "batch_generate_MIB.py"),
                    "--isolated",
                    "--outdir",
                    tmpdir,
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, f"emit failed: {res.stdout}\n{res.stderr}")
            emitted = set(os.listdir(tmpdir))
            self.assertNotIn("context-sources.yaml", emitted)
            self.assertGreaterEqual(len(emitted), 115)


if __name__ == "__main__":
    unittest.main()
