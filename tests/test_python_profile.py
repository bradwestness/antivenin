"""Regression tests for optional types, local calls, and deterministic ports."""

import runpy
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import check_module, run, run_examples, run_scenarios

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
REFUND = EXAMPLES / "refunds/refund_limit.py.v.md"
LENDING = EXAMPLES / "lending/checkout.py.v.md"
Z3 = shutil.which("z3")
RETURN_OPTIONAL = """
# optional
## Permissions
- Only: `pure`
## Behavior
### `value(x: int | None = None) -> int | None`
- Returns `result == x`
"""


class PythonProfileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.spec = Path(directory.name) / "module.py.v.md"
        self.source = self.spec.with_name("module.py")

    def pair(self, spec, code):
        self.spec.write_text(textwrap.dedent(spec), encoding="utf-8")
        self.source.write_text(textwrap.dedent(code), encoding="utf-8")

    def copy_pair(self, path, edit=lambda text: text):
        self.pair(
            path.read_text(), edit(path.with_name(path.name.removesuffix(".v.md")).read_text())
        )

    def test_optional_refunds_run_with_plain_python(self):
        function = runpy.run_path(str(REFUND.with_name("refund_limit.py")))["refund_limit"]
        self.assertEqual(function(1000), 1000)
        self.assertEqual(function(1000, override_cents=None), 1000)
        self.assertEqual(function(1000, override_cents=0), 0)
        module, issues = check_module(REFUND)
        self.assertEqual(issues, [])
        self.assertEqual(run_examples(module), (6, None))
        omitted, explicit = module.examples[:2]
        self.assertNotIn("override_cents", omitted.kwargs)
        self.assertIsNone(explicit.kwargs["override_cents"])

    def test_helper_cycles_fail_closed(self):
        self.copy_pair(
            REFUND,
            lambda text: text.replace(
                "return candidate", "return _choose_limit(candidate, fallback=fallback)"
            ),
        )
        report = run([self.spec], proof=False)
        self.assertEqual(report["stage"], "capabilities")
        self.assertIn("Recursive", report["diagnostics"][0]["message"])

    def test_global_helper_hidden_by_assignment_cannot_be_inlined(self):
        self.copy_pair(
            REFUND,
            lambda text: text.replace(
                "    return _choose_limit",
                "    if False:\n        _choose_limit = 0\n    return _choose_limit",
            ),
        )
        report = run([self.spec], proof=False)
        self.assertEqual(report["stage"], "capabilities")

    def test_unguarded_optional_arithmetic_fails(self):
        self.pair(RETURN_OPTIONAL, "def value(x: int | None = None) -> int | None: return x + 0\n")
        self.assertEqual(run([self.spec], proof=False)["stage"], "check")

    @unittest.skipUnless(Z3, "Z3 is required for short-circuit proof tests")
    def test_short_circuit_guards_narrow_optional_values(self):
        spec = """
        # retry
        ## Permissions
        - Only: `pure`
        ## Behavior
        ### `retry(status: int | None) -> bool`
        - Returns `result == (status is not None and unwrap(status) >= 500)`
        """
        for body, expected_stage in (
            ("return status is not None and status >= 500", "ok"),
            ("return not (None is status or status < 500)", "ok"),
            (
                "if not (status is not None and status >= 500):\n"
                "        return False\n"
                "    return status >= 500",
                "ok",
            ),
            ("return status is not None or status >= 500", "check"),
            ("return status is not None and status > 500", "proof"),
        ):
            with self.subTest(body=body):
                self.pair(spec, f"def retry(status: int | None) -> bool:\n    {body}\n")
                report = run([self.spec], proof=True, z3=Z3)
                self.assertEqual(report["stage"], expected_stage, report["diagnostics"])

    @unittest.skipUnless(Z3, "Z3 is required for optional witness tests")
    def test_optional_witness_can_contain_none(self):
        self.pair(RETURN_OPTIONAL, "def value(x: int | None = None) -> int | None: return 0\n")
        spec = self.spec.read_text()
        self.spec.write_text(spec.replace("- Returns", "- Given `x is None`\n- Returns"))
        report = run([self.spec], proof=True, z3=Z3)
        self.assertEqual(validate_report(report), [])
        self.assertEqual(report["stage"], "proof")
        self.assertEqual(report["diagnostics"][0]["witness"]["inputs"], {"x": None})

    @unittest.skipUnless(Z3, "Z3 is required for optional witness tests")
    def test_optional_witness_can_decode_negative_payload(self):
        self.pair(RETURN_OPTIONAL, "def value(x: int | None = None) -> int | None: return 0\n")
        spec = self.spec.read_text()
        self.spec.write_text(spec.replace("- Returns", "- Given `x == -5`\n- Returns"))
        report = run([self.spec], proof=True, z3=Z3)
        self.assertEqual(report["diagnostics"][0]["witness"]["inputs"], {"x": -5})

    def test_clock_db_scenarios_are_repeatable_without_solver(self):
        checkout = runpy.run_path(str(LENDING.with_name("checkout.py")))["checkout"]
        rows = {}
        self.assertIs(
            checkout(7, 1000, clock=lambda: 0, load=rows.get, store=rows.__setitem__), True
        )
        self.assertEqual(rows, {7: 1000})
        report = run([LENDING], proof=True, z3="missing")
        self.assertEqual(validate_report(report), [])
        self.assertTrue(report["passed"])
        self.assertEqual(report["summary"]["proofs_proved"], 0)
        self.assertEqual(report["extensions"]["scenarios_checked"], 2)
        self.assertEqual(report, run([LENDING], proof=True, z3="missing"))

    def test_expiry_boundary_bug_produces_scenario_witness(self):
        self.copy_pair(LENDING, lambda text: text.replace("now < expiry", "now <= expiry"))
        report = run([self.spec], proof=True, z3="missing")
        [issue] = report["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertEqual(issue["witness"]["kind"], "scenario")
        self.assertEqual(issue["witness"]["expected"], True)
        self.assertEqual(issue["witness"]["actual"], False)

    def test_scenario_rejects_ambient_io_before_execution(self):
        self.copy_pair(LENDING, lambda text: text.replace("now = clock()", "now = open('ambient')"))
        self.assertEqual(run([self.spec], proof=False)["stage"], "capabilities")

    def test_scenario_requires_explicit_clock_initialization(self):
        self.copy_pair(LENDING)
        spec = self.spec.read_text()
        self.spec.write_text(spec.replace('- Given `clock = "1970-01-01T00:00:00Z"`\n', ""))
        module, issues = check_module(self.spec)
        self.assertEqual(issues, [])
        _, issue = run_scenarios(module)
        self.assertIn("Initialize the virtual clock", issue.message)

    def test_scenario_cannot_inject_undeclared_capability_or_override_a_port(self):
        self.copy_pair(LENDING)
        spec = self.spec.read_text()
        for before, after, stage in [
            ("clock, db", "clock", "capabilities"),
            ("checkout(7, 1000)", "checkout(7, 1000, clock=1)", "parse"),
        ]:
            with self.subTest(stage=stage):
                self.spec.write_text(spec.replace(before, after))
                self.assertEqual(run([self.spec], proof=False)["stage"], stage)
