"""Modular verification, binding refinement, and foreign digest checks."""

import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import run

FIXTURES = Path(__file__).resolve().parents[1] / "conformance"
Z3 = shutil.which("z3")


@unittest.skipUnless(Z3, "Z3 is required for modular contracts")
class DependencyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "pyproject.toml").touch()
        for name in ("composition", "federation"):
            shutil.copytree(FIXTURES / name, self.root / name)

    def change(self, name, old, new):
        path = self.root / name
        self.assertIn(old, path.read_text())
        path.write_text(path.read_text().replace(old, new))

    def check(self, name):
        report = run([self.root / name], proof=True, z3=Z3)
        self.assertEqual(validate_report(report), [])
        return report

    def test_bound_interface_is_proved_and_executed(self):
        report = self.check("composition/checkout.py.v.md")
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["summary"]["examples_checked"], 2)

    def test_given_check_is_required_at_the_modular_call(self):
        self.change("composition/checkout.py.v.md", "- Given `cents >= 0`\n", "")
        [issue] = self.check("composition/checkout.py.v.md")["diagnostics"]
        self.assertIn("may violate its Given", issue["message"])
        self.assertLess(issue["witness"]["inputs"]["cents"], 0)

    def test_binding_refinement_failure(self):
        self.change("composition/gateway.py.v.md", "result > cents", "result == cents + 2")
        [issue] = self.check("composition/checkout.py.v.md")["diagnostics"]
        self.assertIn("refines checkout/gateway", issue["target"])
        self.assertEqual(issue["stage"], "proof")

    def test_missing_interface_binding_fails_before_export(self):
        self.change(
            "composition/checkout.py.v.md", "- `checkout/gateway` = `checkout/pricing`\n", ""
        )
        [issue] = self.check("composition/checkout.py.v.md")["diagnostics"]
        self.assertIn("Unbound interface", issue["message"])
        self.assertEqual(issue["stage"], "dependencies")

    def test_attested_rust_spec_and_changed_digest(self):
        consumer = "federation/consumer.py.v.md"
        self.assertTrue(self.check(consumer)["passed"])
        self.change("federation/fees.rs.v.md", "# federation/fees", "# federation/fees\n\nEdited.")
        [issue] = self.check(consumer)["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("digest differs", issue["message"])

    def test_closed_world_topology_rejects_missing_edge(self):
        consumer = "federation/consumer.py.v.md"
        self.change(consumer, "  federation/consumer -->|pure| federation/fees\n", "")
        [issue] = self.check(consumer)["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("Topology differs", issue["message"])
