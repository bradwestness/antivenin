"""Native suite regressions for the supported Core section 11 subset."""

import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import run

NATIVE = Path(__file__).resolve().parents[1] / "conformance/native"


class NativeVerificationTests(unittest.TestCase):
    def test_native_suites_and_expected_failure(self):
        report = run([NATIVE], proof=True, z3="missing")
        self.assertEqual(validate_report(report), [])
        self.assertTrue(report["passed"])
        self.assertEqual(report["extensions"]["native_tests_checked"], 3)
        self.assertEqual(report["extensions"]["expected_failures"], 1)

    def test_expected_failure_rejects_wrong_stage_and_unexpected_pass(self):
        fixture = NATIVE / "native_negative.py.v.md"
        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory) / fixture.name
            code = spec.with_name("native_negative.py")
            spec.write_text(fixture.read_text().replace("`scenario`", "`proof`"))
            code.write_text("def test_rejects_regression() -> bool:\n    return False\n")
            self.assertEqual(run([spec], proof=True)["stage"], "scenario")
            code.write_text("def test_rejects_regression() -> bool:\n    return True\n")
            issue = run([spec], proof=True)["diagnostics"][0]
            self.assertIn("Expected failure", issue["message"])
