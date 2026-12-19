"""Modular verification, binding refinement, and foreign digest checks."""

import json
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

    def test_class_binding_checks_and_runs_the_selected_method(self):
        service = "composition/typed_checkout.py.v.md"
        self.assertTrue(self.check(service)["passed"])
        self.change("composition/typed_checkout.py", "CappedDiscount(10)", "CappedDiscount(-1)")
        [issue] = self.check(service)["diagnostics"]
        self.assertEqual(issue["stage"], "proof")

    def test_missing_interface_binding_fails_before_export(self):
        self.change(
            "composition/checkout.py.v.md", "- `checkout/gateway` = `checkout/pricing`\n", ""
        )
        [issue] = self.check("composition/checkout.py.v.md")["diagnostics"]
        self.assertIn("Unbound interface", issue["message"])
        self.assertEqual(issue["stage"], "dependencies")

    def test_nested_python_project_can_import_from_the_polyglot_workspace(self):
        (self.root / ".git").mkdir()
        (self.root / "composition/pyproject.toml").touch()
        consumer = "composition/checkout.py.v.md"
        self.change(
            consumer,
            "`gateway.py.v.md`",
            "`gateway.py.v.md`\n- `fees` from `../federation/fees.rs.v.md`",
        )
        self.change(
            consumer,
            "  checkout/gateway -->|pure| checkout/pricing",
            "  checkout/gateway -->|pure| checkout/pricing\n  checkout/service -->|pure| federation/fees",
        )
        report = self.check(consumer)
        self.assertTrue(report["passed"], report)

    def test_attested_rust_spec_and_changed_digest(self):
        consumer = "federation/consumer.py.v.md"
        self.assertTrue(self.check(consumer)["passed"])
        self.change("federation/fees.rs.v.md", "# federation/fees", "# federation/fees\n\nEdited.")
        [issue] = self.check(consumer)["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("digest differs", issue["message"])

    def test_malformed_attestation_reports_a_dependency_error(self):
        sidecar = self.root / "federation/fees.rs.v.md.verified.json"
        original = json.loads(sidecar.read_text())
        for field in ("extensions", "tool", "digests", "stage"):
            with self.subTest(field=field):
                sidecar.write_text(json.dumps({**original, field: None}))
                [issue] = self.check("federation/consumer.py.v.md")["diagnostics"]
                self.assertEqual(issue["stage"], "dependencies")

    def test_linked_artifact_examples_are_required(self):
        pricing = self.root / "composition/pricing.py.v.md"
        with pricing.open("a") as output:
            output.write("\n| cents | returns |\n| --- | --- |\n| 0 | 2 |\n")
        [issue] = self.check("composition/checkout.py.v.md")["diagnostics"]
        self.assertIn("pricing.py.v.md", issue["spec"])
        self.assertEqual(issue["stage"], "scenario")

    def test_malformed_sequence_precedes_unresolved_import(self):
        spec = self.root / "invalid.py.v.md"
        spec.write_text(
            "# Broken\n\n## Imports\n- `absent.py.v.md`\n\n"
            "## Behavior\n### `f() -> int`\n\n"
            "## Sequence: malformed\n```mermaid\nunknownDiagram\n```\n"
        )
        [issue] = self.check("invalid.py.v.md")["diagnostics"]
        self.assertEqual(issue["stage"], "parse")
        self.assertIn("sequenceDiagram", issue["message"])

    def test_malformed_assertion_precedes_unresolved_import(self):
        spec = self.root / "invalid.py.v.md"
        spec.write_text(
            "# Broken\n\n## Imports\n- `absent.py.v.md`\n\n"
            "## Behavior\n### `f() -> int`\n\n"
            "#### Scenario: malformed assertion\n- When `f()`\n- Then `returns bogus 10`\n"
        )
        [issue] = self.check("invalid.py.v.md")["diagnostics"]
        self.assertEqual(issue["stage"], "parse")
        self.assertIn("scenario assertion", issue["message"])

    def test_removed_import_capability_alias_is_rejected(self):
        consumer = "federation/consumer.py.v.md"
        self.change(consumer, "(allow: `pure`)", "(allow: `console`)")
        [issue] = self.check(consumer)["diagnostics"]
        self.assertEqual(issue["stage"], "parse")

    def test_linked_module_topology_is_checked(self):
        pricing = self.root / "composition/pricing.py.v.md"
        with pricing.open("a") as output:
            output.write("\n## Topology\n```mermaid\nflowchart LR\n")
            output.write("  checkout/pricing -->|pure| phantom\n```\n")
        [issue] = self.check("composition/checkout.py.v.md")["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("Topology differs", issue["message"])

    def test_closed_world_topology_rejects_missing_edge(self):
        consumer = "federation/consumer.py.v.md"
        self.change(consumer, "  federation/consumer -->|pure| federation/fees\n", "")
        [issue] = self.check(consumer)["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("Topology differs", issue["message"])

    def test_interface_call_abstracts_over_bound_concrete_body(self):
        # checkout/pricing returns cents + 1, but checkout/gateway only guarantees result > cents.
        self.change("composition/checkout.py.v.md", "result > cents", "result == cents + 1")
        [issue] = self.check("composition/checkout.py.v.md")["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertEqual(issue["target"], "charge")
        self.assertIn("postcondition", issue["message"])

    def test_class_interface_binding_abstracts_over_bound_concrete_method(self):
        # CappedDiscount(10).discount returns min(cents, 10), but checkout/policy only guarantees 0 <= result <= cents.
        self.change(
            "composition/typed_checkout.py.v.md",
            "0 <= result <= cents",
            "result >= cents - 10",
        )
        [issue] = self.check("composition/typed_checkout.py.v.md")["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertEqual(issue["target"], "subtotal")
        self.assertIn("postcondition", issue["message"])
