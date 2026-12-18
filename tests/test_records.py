"""Structural invariants are assumptions on entry and guarantees on exit."""

import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import run

FIXTURES = Path(__file__).resolve().parents[1] / "conformance/records"
Z3 = shutil.which("z3")


@unittest.skipUnless(Z3, "Z3 is required for structural proofs")
class RecordTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        shutil.copytree(FIXTURES, root, dirs_exist_ok=True)
        self.spec = root / "counter.py.v.md"
        self.code = root / "counter.py"

    def verify(self):
        report = run([self.spec], proof=True, z3=Z3)
        self.assertEqual(validate_report(report), [])
        return report

    def test_proof_uses_the_invariant_and_executes_all_record_fixture_forms(self):
        report = self.verify()
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["summary"]["examples_checked"], 7)

    def test_bad_record_return_has_typed_input_witness(self):
        text = self.code.read_text().replace("return Counter(1000)", "return Counter(1001)")
        self.code.write_text(text)
        [issue] = self.verify()["diagnostics"]
        self.assertIn("Counter invariant", issue["message"])
        witness = issue["witness"]["inputs"]
        self.assertIn(witness["c"]["value"], range(1001))
        self.assertGreater(witness["delta"] + witness["c"]["value"], 1000)

    def test_linked_module_inherits_record_invariants(self):
        consumer = self.spec.with_name("counter_service.py.v.md")
        self.assertTrue(run([consumer], proof=True, z3=Z3)["passed"])
        implementation = self.spec.with_name("counter_service.py")
        implementation.write_text(
            implementation.read_text().replace(
                "return counter.increment(current, amount)", "return Counter(1001)"
            )
        )
        [issue] = run([consumer], proof=True, z3=Z3)["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertIn("Counter invariant", issue["message"])

    def test_unknown_invariant_fields_fail(self):
        self.spec.write_text(self.spec.read_text().replace("0 <= value <=", "0 <= Value <="))
        [issue] = self.verify()["diagnostics"]
        self.assertIn("Unknown contract name 'Value'", issue["message"])
