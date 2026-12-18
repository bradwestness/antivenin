"""Core arithmetic modes through the verifier and the real Python artifact."""

import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import run

FIXTURES = Path(__file__).resolve().parents[1] / "conformance/arithmetic"
Z3 = shutil.which("z3")


@unittest.skipUnless(Z3, "Z3 is required for arithmetic proofs")
class ArithmeticTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        shutil.copytree(FIXTURES, self.root, dirs_exist_ok=True)
        (self.root / "pyproject.toml").touch()

    def verify(self, name: str) -> dict:
        report = run([self.root / f"{name}.py.v.md"], proof=True, z3=Z3)
        self.assertEqual(validate_report(report), [])
        return report

    def change(self, name: str, old: str, new: str) -> None:
        file = self.root / name
        original = file.read_text()
        self.assertIn(old, original)
        file.write_text(original.replace(old, new))

    def test_checked_and_wrapping_examples_execute_as_python(self):
        for name, proofs in (("checked", 2), ("wrapping", 2), ("floating", 5)):
            with self.subTest(name=name):
                report = self.verify(name)
                self.assertTrue(report["passed"], report)
                self.assertEqual(report["summary"]["proofs_proved"], proofs)

    def test_checked_overflow_in_discarded_assignment(self):
        self.change("checked.py", "return value + 1", "discarded = value - 1\n    return value + 1")
        [issue] = self.verify("checked")["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertIn("overflow", issue["message"])
        self.assertEqual(issue["witness"]["inputs"], {"value": -2147483648})

    def test_checked_minimum_division_by_negative_one_is_rejected(self):
        self.change(
            "checked.py.v.md",
            " and (value != -9223372036854775808 or divisor != -1)",
            "",
        )
        [issue] = self.verify("checked")["diagnostics"]
        self.assertIn("divided by -1", issue["message"])
        self.assertEqual(issue["witness"]["inputs"], {"value": -9223372036854775808, "divisor": -1})

    def test_bit_vector_contract_does_not_wrap_python_values_implicitly(self):
        self.change(
            "wrapping.py",
            "    if value == 2147483647:\n        return -2147483648\n",
            "",
        )
        [issue] = self.verify("wrapping")["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertEqual(issue["witness"]["inputs"], {"value": 2147483647})

    def test_guarded_division_and_conditional_contract(self):
        self.change(
            "checked.py.v.md",
            "- Returns `result == value + 1`",
            "- Returns `result == if value between -2147483648 and 2147483646 then value + 1 else 0`",
        )
        self.change(
            "checked.py",
            "return value + 1",
            "return value + (1 if value == 0 else value // value)",
        )
        self.assertTrue(self.verify("checked")["passed"])

    def test_directory_overflow_inherits_and_rejects_conflicting_modes(self):
        (self.root / "_package.py.v.md").write_text("# package\n\n## Limits\n- Overflow: checked\n")
        self.change("checked.py.v.md", "## Limits\n\n- Overflow: checked\n\n", "")
        self.assertTrue(self.verify("checked")["passed"])
        self.assertEqual(self.verify("wrapping")["stage"], "parse")

    def test_unreachable_private_helper_still_requires_safe_arithmetic(self):
        helper = "\n\ndef _unused(value: int) -> int:\n    return 1 // value\n"
        file = self.root / "checked.py"
        file.write_text(file.read_text() + helper)
        [issue] = self.verify("checked")["diagnostics"]
        self.assertEqual(issue["target"], "_unused")
        self.assertEqual(issue["witness"]["inputs"], {"value": 0})

    def test_examples_outside_the_precondition_report_runtime_errors(self):
        file = self.root / "checked.py.v.md"
        file.write_text(file.read_text() + "| 1 | 0 | 1 |\n")
        [issue] = self.verify("checked")["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertIn("ZeroDivisionError", issue["message"])

    def test_bv_divisor_is_checked_after_width_conversion(self):
        self.change("wrapping.py.v.md", "(value & 255)", "value / 4294967296")
        self.change("wrapping.py", "return value & 255", "return 0")
        [issue] = self.verify("wrapping")["diagnostics"]
        self.assertIn("division or remainder by zero", issue["message"])
