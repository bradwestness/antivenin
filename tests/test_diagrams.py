"""Executable Core diagrams exercise native calls over a closed domain."""

import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import run

FIXTURES = Path(__file__).resolve().parents[1] / "conformance/diagrams"
Z3 = shutil.which("z3")


@unittest.skipUnless(Z3, "Z3 is required for the contracts preceding the diagrams")
class DiagramTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        shutil.copytree(FIXTURES, self.root, dirs_exist_ok=True)

    def verify(self, name: str):
        report = run([self.root / f"{name}.py.v.md"], proof=True, z3=Z3)
        self.assertEqual(validate_report(report), [])
        return report

    def change(self, filename: str, old: str, new: str):
        path = self.root / filename
        path.write_text(path.read_text().replace(old, new))

    def test_state_machine_and_sequence_cover_the_reference_order_workflow(self):
        report = self.verify("orders")
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["summary"]["state_machines_verified"], 1)
        self.assertEqual(report["extensions"]["sequences_checked"], 1)

    def test_omitted_transition_must_reject(self):
        self.change(
            "orders.py",
            "    return Rejected(1)",
            "    if state == OrderState.Pending and event == OrderEvent.Ship:\n"
            "        return Applied(OrderState.Shipped)\n"
            "    return Rejected(1)",
        )
        report = self.verify("orders")
        [issue] = report["diagnostics"]
        self.assertEqual(report["stage"], "scenario")
        self.assertEqual(report["summary"]["state_machines_verified"], 0)
        self.assertEqual(issue["witness"]["inputs"], {"state": "Pending", "event": "Ship"})

    def test_extra_state_is_rejected_before_execution(self):
        self.change("orders.py", "    Cancelled = 3", "    Cancelled = 3\n    Refunded = 4")
        [issue] = self.verify("orders")["diagnostics"]
        self.assertEqual(issue["stage"], "parse")
        self.assertIn("exactly", issue["message"])

    def test_sequence_failure_includes_seed(self):
        self.change("sequence.py.v.md", "Counter-->>Caller: 5", "Counter-->>Caller: 6")
        [issue] = self.verify("sequence")["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertEqual(issue["witness"]["seed"], 12)
        self.assertEqual(issue["witness"]["actual"], 5)
