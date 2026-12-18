import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.document import heading_signature
from antivenin.verification import check_module, run, run_examples

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "refunds"
REFUND_SPEC = (EXAMPLE / "refunds.py.v.md").read_text(encoding="utf-8")
REFUND_SOURCE = (EXAMPLE / "refunds.py").read_text(encoding="utf-8")
Z3 = shutil.which("z3")


class VerificationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "refunds.py.v.md"
        self.source = self.path.with_name("refunds.py")

    def write_pair(self, spec=REFUND_SPEC, source=REFUND_SOURCE):
        self.path.write_text(textwrap.dedent(spec), encoding="utf-8")
        self.source.write_text(textwrap.dedent(source), encoding="utf-8")

    def run_pair(self, *, proof=False, z3="z3"):
        report = run([self.path], proof=proof, z3=z3)
        self.assertEqual(validate_report(report), [])
        return report

    def test_check_does_not_need_z3(self):
        self.write_pair()
        report = self.run_pair(z3="missing")
        self.assertTrue(report["passed"])
        self.assertEqual(report["summary"]["proofs_proved"], 0)
        self.assertEqual(report["summary"]["examples_checked"], 0)

    def test_default_omission_is_a_normal_call(self):
        self.write_pair()
        module, issues = check_module(self.path)
        self.assertEqual(issues, [])
        self.assertIsNotNone(module)
        [initial, *_] = module.examples
        self.assertEqual(initial.args, ())
        self.assertEqual(initial.kwargs, {"amount_cents": 500, "captured_cents": 1000})
        self.assertEqual(initial.inputs["refunded_cents"], 0)

    def test_signature_drift_is_rejected(self):
        variants = [
            REFUND_SOURCE.replace("refunded_cents: int = 0", "refunded_cents: int = 1"),
            REFUND_SOURCE.replace(", *,", ","),
            REFUND_SOURCE.replace("captured_cents", "capture_cents"),
        ]
        for changed in variants:
            with self.subTest(source=changed):
                self.write_pair(source=changed)
                report = self.run_pair()
                self.assertEqual(report["stage"], "export")
                self.assertFalse(report["passed"])

    def test_static_error_precedes_export_drift(self):
        self.write_pair(source=REFUND_SOURCE.replace("captured_cents: int", "capture_cents: int"))
        self.assertEqual(self.run_pair()["stage"], "check")

    def test_capability_error_precedes_missing_export(self):
        self.write_pair(source="def surprise() -> int:\n    return open('secret')\n")
        self.assertEqual(self.run_pair()["stage"], "capabilities")

    def test_rejects_invalid_module_name_and_malformed_permissions(self):
        for spec in (
            REFUND_SPEC.replace("# shop/refunds", "# !shop/refunds"),
            REFUND_SPEC.replace("- Only:", "- Only"),
        ):
            with self.subTest(title=spec.splitlines()[0]):
                self.write_pair(spec=spec)
                self.assertEqual(self.run_pair()["stage"], "parse")

    def test_out_of_range_simulation_seed_is_a_parse_diagnostic(self):
        self.write_pair(
            spec=REFUND_SPEC
            + "\n#### Simulate (1 seeds, seed_start: "
            + "9" * 5000
            + ")\n- `true`\n"
        )
        [issue] = self.run_pair()["diagnostics"]
        self.assertEqual(issue["stage"], "parse")
        self.assertIn("outside its specified range", issue["message"])

    def test_invalid_default_type_is_rejected(self):
        self.write_pair(
            spec=REFUND_SPEC.replace("refunded_cents: int = 0", "refunded_cents: int = False")
        )
        self.assertEqual(self.run_pair()["stage"], "parse")

    def test_positional_only_omission_does_not_shift_later_arguments(self):
        spec = REFUND_SPEC.replace(
            "amount_cents: int, *, captured_cents: int, refunded_cents: int = 0",
            "amount_cents: int, /, *, captured_cents: int, refunded_cents: int = 0",
        )
        source = REFUND_SOURCE.replace("amount_cents: int, *,", "amount_cents: int, /, *,")
        self.write_pair(spec=spec, source=source)
        module, issues = check_module(self.path)
        self.assertEqual(issues, [])
        self.assertIsNotNone(module)
        self.assertEqual(module.examples[0].args, (500,))
        self.assertEqual(module.examples[0].kwargs, {"captured_cents": 1000})

    def test_module_effects_are_rejected_before_example_execution(self):
        flag = self.path.parent / "executed"
        source = f"open({str(flag)!r}, 'w').close()\n{REFUND_SOURCE}"
        self.write_pair(source=source)
        self.assertEqual(self.run_pair(proof=True, z3="missing")["stage"], "capabilities")
        self.assertFalse(flag.exists())

    def test_unknown_and_unmodeled_constructs_fail_closed(self):
        variants = [
            REFUND_SPEC.replace(
                "## Behavior", "## Invariants\n- `UnknownRecord`: `true`\n\n## Behavior"
            ),
            REFUND_SPEC.replace("- Given `0 <=", "- Given 0 <=").replace(
                "captured_cents`\n- Returns", "captured_cents\n- Returns"
            ),
            REFUND_SPEC.replace("result == (", "result == (len(x) == 0 or "),
            REFUND_SPEC.replace("## Behavior", "## Limits\n- Overflow: invalid\n\n## Behavior"),
            REFUND_SPEC.replace("- Returns", "#### Scenario: unsupported\n- Returns"),
            REFUND_SPEC + "\n| amount_cents | captured_cents | refunded_cents | returns |\n",
        ]
        for spec in variants:
            with self.subTest(spec=spec):
                self.write_pair(spec=spec)
                self.assertFalse(self.run_pair()["passed"])

    def test_missing_z3_is_a_tool_failure(self):
        self.write_pair()
        report = self.run_pair(proof=True, z3=str(self.path.parent / "no-z3"))
        self.assertEqual(report["stage"], "tool")

    def test_no_specs_is_a_failure(self):
        report = run([self.path.parent], proof=False)
        self.assertFalse(report["passed"])
        self.assertEqual(validate_report(report), [])

    def test_python_parameter_syntax(self):
        name, signature = heading_signature("f(first: int, /, *, flag: bool = False) -> bool", 1)
        self.assertEqual(name, "f")
        self.assertEqual(str(signature), "(first: int, /, *, flag: bool = False) -> bool")

    @unittest.skipUnless(Z3, "Z3 is required for proof tests")
    def test_real_solver_proves_refund_and_runs_example_rows(self):
        self.write_pair()
        report = self.run_pair(proof=True, z3=Z3)
        self.assertTrue(report["passed"])
        self.assertEqual(report["summary"]["proofs_proved"], 1)
        self.assertEqual(report["summary"]["examples_checked"], 4)

    @unittest.skipUnless(Z3, "Z3 is required for proof tests")
    def test_real_solver_refutes_refund_boundary_bug(self):
        self.write_pair(
            source=REFUND_SOURCE.replace("amount_cents <= remaining", "amount_cents < remaining")
        )
        module, issues = check_module(self.path)
        self.assertEqual(issues, [])
        self.assertIsNotNone(module)
        self.assertEqual(run_examples(module), (4, None))
        report = self.run_pair(proof=True, z3=Z3)
        self.assertFalse(report["passed"])
        [issue] = report["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertEqual(issue["witness"]["kind"], "smt")
        inputs = issue["witness"]["inputs"]
        self.assertGreater(inputs["amount_cents"], 0)
        self.assertEqual(
            inputs["amount_cents"], inputs["captured_cents"] - inputs["refunded_cents"]
        )
        self.assertEqual(report["summary"]["examples_checked"], 0)
        self.assertEqual(report, self.run_pair(proof=True, z3=Z3))

    @unittest.skipUnless(Z3, "Z3 is required for proof tests")
    def test_inconsistent_given_is_rejected(self):
        self.write_pair(spec=REFUND_SPEC.replace("0 <= refunded_cents <= captured_cents", "false"))
        report = self.run_pair(proof=True, z3=Z3)
        self.assertEqual(report["stage"], "proof")
        self.assertIn("unsatisfiable", report["diagnostics"][0]["message"])

    @unittest.skipUnless(Z3, "Z3 is required for proof tests")
    def test_when_clauses_and_python_branches(self):
        source = """
        def abs_value(x: int) -> int:
            if x < 0:
                value = -x
            else:
                value = x
            return value
        """
        spec = """
        # abs

        ## Permissions
        - Only: `pure`

        ## Behavior
        ### `abs_value(x: int) -> int`
        - Returns `result >= 0`
        - When `x < 0`, returns `result == -x`
        - When `x >= 0`, returns `result == x`
        """
        self.write_pair(spec=spec, source=source)
        self.assertTrue(self.run_pair(proof=True, z3=Z3)["passed"])

    @unittest.skipUnless(Z3, "Z3 is required for proof tests")
    def test_wrong_markdown_expectation_reports_example_witness(self):
        self.write_pair(
            spec=REFUND_SPEC.replace(
                "| 500          | 1000           |                | true",
                "| 500          | 1000           |                | false",
            )
        )
        [issue] = self.run_pair(proof=True, z3=Z3)["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertEqual(issue["witness"]["inputs"]["refunded_cents"], 0)
        self.assertIs(issue["witness"]["actual"], True)

    def test_module_cli_exit_and_json(self):
        self.write_pair()
        process = subprocess.run(
            [sys.executable, "-m", "antivenin", "check", "--json", str(self.path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertTrue(json.loads(process.stdout)["passed"])
