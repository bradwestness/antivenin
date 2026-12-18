import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is required for collection tests")
class PytestIntegrationTests(unittest.TestCase):
    def test_markdown_rows_collect_and_run_as_pytest_items(self):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--override-ini",
                "addopts=",
                "-p",
                "antivenin.pytest_plugin",
                str(EXAMPLES),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("4 passed", result.stdout)
