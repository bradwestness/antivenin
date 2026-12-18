import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import check_module, run, run_examples

POLICY = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "django-polls"
    / "polls"
    / "eligibility.py.v.md"
)
Z3 = shutil.which("z3")


class PollsCaseStudyTests(unittest.TestCase):
    def test_runs_markdown_examples_without_loading_django(self):
        checked, issues = check_module(POLICY)
        self.assertEqual(issues, [])
        self.assertIsNotNone(checked)
        self.assertEqual(run_examples(checked), (7, None))

    @unittest.skipUnless(Z3, "Z3 is required for the proof example")
    def test_proves_the_voting_policy(self):
        report = run([POLICY], proof=True, z3=Z3)
        self.assertEqual(validate_report(report), [])
        self.assertTrue(report["passed"])
        self.assertEqual(report["summary"]["proofs_proved"], 1)
        self.assertEqual(report["summary"]["examples_checked"], 7)

    @unittest.skipUnless(Z3, "Z3 is required for the proof example")
    def test_refutes_a_duplicate_at_opening_even_when_examples_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory) / POLICY.name
            source = spec.with_name("eligibility.py")
            spec.write_text(POLICY.read_text(encoding="utf-8"), encoding="utf-8")
            original = POLICY.with_name(source.name).read_text(encoding="utf-8")
            source.write_text(
                original.replace(
                    "and not already_voted", "and (not already_voted or now == opens_at)"
                ),
                encoding="utf-8",
            )
            checked, issues = check_module(spec)
            self.assertEqual(issues, [])
            self.assertIsNotNone(checked)
            self.assertEqual(run_examples(checked), (7, None))
            report = run([spec], proof=True, z3=Z3)
        self.assertEqual(validate_report(report), [])
        self.assertEqual(report["stage"], "proof")
        [diagnostic] = report["diagnostics"]
        values = diagnostic["witness"]["inputs"]
        self.assertIs(values["already_voted"], True)
        self.assertEqual(values["now"], values["opens_at"])
        self.assertLess(values["opens_at"], values["closes_at"])
