import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is required for collection tests")
class PytestIntegrationTests(unittest.TestCase):
    def test_markdown_rows_collect_and_run_as_pytest_items(self):
        for example, count in [("refunds", 10), ("django-polls", 7), ("lending", 2)]:
            with self.subTest(example=example):
                self.assert_example_passes(example, count)

    def assert_example_passes(self, example, count):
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
                str(EXAMPLES / example),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"{count} passed", result.stdout)
