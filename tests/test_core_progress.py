"""Executable coverage of the added Core subsets."""

import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import run

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
Z3 = shutil.which("z3")


class CoreProgressTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_manifest_inherits_and_rejects_widening_after_deny(self):
        fixtures = self.root / "permissions"
        shutil.copytree(ROOT / "conformance/permissions", fixtures)
        (fixtures / "pyproject.toml").touch()
        spec = fixtures / "store/lookup.py.v.md"
        report = run([fixtures], proof=True, z3="missing")
        self.assertEqual(validate_report(report), [])
        self.assertTrue(report["passed"])
        self.assertEqual(report["extensions"]["scenarios_checked"], 1)
        spec.write_text(
            spec.read_text().replace(
                "## Behavior", "## Permissions\n- Only: `clock, db`\n\n## Behavior"
            )
        )
        report = run([spec], proof=True)
        self.assertEqual(report["stage"], "parse")
        self.assertIn("widen", report["diagnostics"][0]["message"])

    def test_interface_without_implementation_and_missing_binding(self):
        shutil.copytree(EXAMPLES / "interfaces", self.root, dirs_exist_ok=True)
        interface = self.root / "quote_policy.py.v.md"
        impl = self.root / "capped_quote.py.v.md"
        self.assertTrue(run([interface], proof=True, z3="missing")["passed"])
        self.root.joinpath("quote_policy.py").touch()
        self.assertEqual(run([interface], proof=True)["stage"], "export")
        self.root.joinpath("quote_policy.py").unlink()
        interface.unlink()
        self.assertEqual(run([impl], proof=True)["stage"], "dependencies")

    @unittest.skipUnless(Z3, "Z3 is required for refinement")
    def test_refinement_rejects_strengthened_precondition(self):
        shutil.copytree(EXAMPLES / "interfaces", self.root, dirs_exist_ok=True)
        path = self.root / "capped_quote.py.v.md"
        self.assertTrue(run([path], proof=True, z3=Z3)["passed"])
        path.write_text(path.read_text().replace("cents >= 0", "cents > 0"))
        [issue] = run([path], proof=True, z3=Z3)["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertIn("strengthens", issue["message"])
        self.assertEqual(issue["witness"]["inputs"]["cents"], 0)

    @unittest.skipUnless(Z3, "Z3 is required for refinement")
    def test_interface_postcondition_is_enforced(self):
        shutil.copytree(EXAMPLES / "interfaces", self.root, dirs_exist_ok=True)
        path = self.root / "capped_quote.py.v.md"
        code = self.root / "capped_quote.py"
        code.write_text(
            code.read_text().replace("return cents if cents <= limit else limit", "return cents")
        )
        [issue] = run([path], proof=True, z3=Z3)["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertIn("refines", issue["target"])
        self.assertTrue(issue["file"].endswith("quote_policy.py.v.md"))

    @unittest.skipUnless(Z3, "Z3 is required for fuzz assertions")
    def test_fuzz_runs_endpoints_and_reports_failing_seed(self):
        shutil.copytree(EXAMPLES / "refunds", self.root, dirs_exist_ok=True)
        path = self.root / "refund_limit.py.v.md"
        report = run([path], proof=True, z3=Z3)
        self.assertEqual(report["summary"]["examples_checked"], 6)
        self.assertEqual(report["summary"]["fuzz_runs"], 12)
        path.write_text(
            path.read_text().replace("- `result == default_limit_cents`", "- `result < 10000`")
        )
        [issue] = run([path], proof=True, z3=Z3)["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertEqual(issue["witness"]["seed"], 1)
        self.assertEqual(issue["witness"]["inputs"]["default_limit_cents"], 10000)

    def test_simulation_reports_seed_without_requiring_z3(self):
        shutil.copytree(EXAMPLES / "lending", self.root, dirs_exist_ok=True)
        path = self.root / "checkout.py.v.md"
        good = run([path], proof=True, z3="missing")
        self.assertTrue(good["passed"])
        self.assertEqual(good["summary"]["simulations_run"], 3)
        path.write_text(
            path.read_text().replace("checkout(7, 1000) == false", "checkout(7, 1000) == true")
        )
        report = run([path], proof=True, z3="missing")
        self.assertEqual(validate_report(report), [])
        [issue] = report["diagnostics"]
        self.assertEqual(issue["stage"], "simulate")
        self.assertEqual(issue["witness"]["seed"], 7)
