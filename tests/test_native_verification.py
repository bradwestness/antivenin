"""Native suite regressions for the supported Core section 11 subset."""

import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import Diagnostic, SpecExpectFailure, validate_report

from antivenin.errors import IndeterminateDiagnostic
from antivenin.native import expects_failures
from antivenin.verification import run

NATIVE = Path(__file__).resolve().parents[1] / "conformance/native"
Z3 = shutil.which("z3")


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

    def test_expect_failure_is_consistent_on_behavior_across_parse_to_simulate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            # Parse stage on ## Behavior
            parse_spec = root / "bad_parse.py.v.md"
            parse_spec.write_text(
                "# BadParse\n\n"
                "## Expect Failure\n- Stage: `parse`\n\n"
                "## Behavior\n\n"
                "### `broken(result: int) -> int`\n",
                encoding="utf-8",
            )
            report = run([parse_spec], proof=True, z3="missing")
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["extensions"]["expected_failures"], 1)

            # Check stage on ## Behavior with multiple diagnostics at the same stage
            check_spec = root / "bad_check.py.v.md"
            check_spec.write_text(
                "# BadCheck\n\n"
                "## Permissions\n- Only: `pure`\n\n"
                "## Expect Failure\n- Stage: `check`\n- Contains: `second`\n\n"
                "## Behavior\n\n"
                "### `first(x: int) -> int`\n- Returns `result == x`\n\n"
                "### `second(x: int) -> int`\n- Returns `result == x`\n",
                encoding="utf-8",
            )
            (root / "bad_check.py").write_text(
                "def first(x: int) -> int:\n"
                "    return 'nope'\n\n\n"
                "def second(x: int) -> int:\n"
                "    return 'still nope'\n",
                encoding="utf-8",
            )
            report = run([check_spec], proof=True, z3="missing")
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["extensions"]["expected_failures"], 1)

            # Export stage on ## Behavior
            export_spec = root / "bad_export.py.v.md"
            export_spec.write_text(
                "# BadExport\n\n"
                "## Permissions\n- Only: `pure`\n\n"
                "## Expect Failure\n- Stage: `export`\n\n"
                "## Behavior\n\n"
                "### `f(x: int) -> int`\n- Returns `result == x`\n",
                encoding="utf-8",
            )
            (root / "bad_export.py").write_text(
                "def f(x: str) -> int:\n    return 0\n", encoding="utf-8"
            )
            report = run([export_spec], proof=True, z3="missing")
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["extensions"]["expected_failures"], 1)

            # Simulate stage on ## Behavior (uses a port so Z3 is not required)
            sim_spec = root / "bad_sim.py.v.md"
            sim_spec.write_text(
                "# BadSim\n\n"
                "## Permissions\n- Only: `clock`\n\n"
                "## Expect Failure\n- Stage: `simulate`\n\n"
                "## Behavior\n\n"
                "### `f(x: int, *, clock: Callable[[], int]) -> int`\n\n"
                "#### Simulate (2 seeds, seed_start: 1)\n"
                "- `f(1) == 2`\n",
                encoding="utf-8",
            )
            (root / "bad_sim.py").write_text(
                "from collections.abc import Callable\n\n\n"
                "def f(x: int, *, clock: Callable[[], int]) -> int:\n"
                "    return x + (clock() - clock())\n",
                encoding="utf-8",
            )
            report = run([sim_spec], proof=True, z3="missing")
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["extensions"]["expected_failures"], 1)

    @unittest.skipUnless(Z3, "Z3 is required for proof-stage expected failure")
    def test_expect_failure_on_behavior_proof_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = root / "bad_proof.py.v.md"
            spec.write_text(
                "# BadProof\n\n"
                "## Permissions\n- Only: `pure`\n\n"
                "## Expect Failure\n- Stage: `proof`\n- Contains: `f`\n\n"
                "## Behavior\n\n"
                "### `f(x: int) -> int`\n"
                "- Returns `result > x`\n",
                encoding="utf-8",
            )
            (root / "bad_proof.py").write_text(
                "def f(x: int) -> int:\n    return x\n", encoding="utf-8"
            )
            report = run([spec], proof=True, z3=Z3)
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["extensions"]["expected_failures"], 1)

    def test_expects_failures_rejects_indeterminate_even_with_matching_sibling(self):
        expected = SpecExpectFailure(stage="proof", contains="f")
        matching = Diagnostic("proof", "Implementation violates postcondition", target="f")
        timeout = IndeterminateDiagnostic("proof", "Z3 timed out", target="g")
        self.assertTrue(expects_failures(expected, [matching, Diagnostic("proof", "other")]))
        self.assertFalse(expects_failures(expected, [matching, timeout]))
        self.assertFalse(expects_failures(expected, [matching, Diagnostic("check", "wrong stage")]))
