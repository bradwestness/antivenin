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

    def test_sequence_dispatches_distinct_participants_with_same_export_name(self):
        (self.root / "pyproject.toml").touch()
        (self.root / "alpha.py.v.md").write_text(
            "# services/alpha\n\n"
            "## Permissions\n- Only: `io`\n\n"
            "## Behavior\n\n"
            "### `status(*, write_stdout: Callable[[bytes], None]) -> str`\n"
            '- Returns `result == "alpha-ok"`\n',
            encoding="utf-8",
        )
        (self.root / "alpha.py").write_text(
            "from collections.abc import Callable\n\n\n"
            "def status(*, write_stdout: Callable[[bytes], None]) -> str:\n"
            "    write_stdout(b'alpha-log')\n"
            "    return 'alpha-ok'\n",
            encoding="utf-8",
        )
        (self.root / "beta.py.v.md").write_text(
            "# services/beta\n\n"
            "## Permissions\n- Only: `io`\n\n"
            "## Behavior\n\n"
            "### `status(*, write_stdout: Callable[[bytes], None]) -> str`\n"
            '- Returns `result == "beta-ok"`\n',
            encoding="utf-8",
        )
        (self.root / "beta.py").write_text(
            "from collections.abc import Callable\n\n\n"
            "def status(*, write_stdout: Callable[[bytes], None]) -> str:\n"
            "    write_stdout(b'beta-log')\n"
            "    return 'beta-ok'\n",
            encoding="utf-8",
        )
        (self.root / "coordinator.py.v.md").write_text(
            "# services/coordinator\n\n"
            "## Permissions\n- Only: `io`\n\n"
            "## Imports\n"
            "- `alpha` from `alpha.py.v.md`\n"
            "- `beta` from `beta.py.v.md`\n\n"
            "## Behavior\n\n"
            "### `status(*, write_stdout: Callable[[bytes], None]) -> str`\n"
            '- Returns `result == "local-ok"`\n\n'
            "## Sequence: distinct status participants\n"
            "```mermaid\n"
            "sequenceDiagram\n"
            "  participant Client\n"
            "  participant Local as services/coordinator\n"
            "  participant A as alpha\n"
            "  participant B as services/beta\n"
            "  Client->>Local: status()\n"
            '  Local-->>Client: "local-ok"\n'
            '  Note over Local: stdout "local-log"\n'
            "  Client->>A: status()\n"
            '  A-->>Client: "alpha-ok"\n'
            '  Note over A: stdout "alpha-log"\n'
            "  Client->>B: status()\n"
            '  B-->>Client: "beta-ok"\n'
            '  Note over B: stdout "beta-log"\n'
            "```\n",
            encoding="utf-8",
        )
        (self.root / "coordinator.py").write_text(
            "from collections.abc import Callable\n\n\n"
            "def status(*, write_stdout: Callable[[bytes], None]) -> str:\n"
            "    write_stdout(b'local-log')\n"
            "    return 'local-ok'\n",
            encoding="utf-8",
        )

        report = self.verify("coordinator")
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["extensions"]["sequences_checked"], 1)

        # Swapping stdout expectations proves each participant ran its own implementation.
        self.change(
            "coordinator.py.v.md",
            'Note over B: stdout "beta-log"',
            'Note over B: stdout "alpha-log"',
        )
        [issue] = self.verify("coordinator")["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertIn("stdout differs", issue["message"])

        # Ambiguous unbound receiver when multiple participants export status() must fail.
        self.change(
            "coordinator.py.v.md",
            'Note over B: stdout "alpha-log"',
            'Note over B: stdout "beta-log"',
        )
        self.change("coordinator.py.v.md", "participant A as alpha", "participant A")
        [issue] = self.verify("coordinator")["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("Ambiguous or unbound", issue["message"])

        # Explicitly unbound `as` target must also fail at dependencies.
        self.change("coordinator.py.v.md", "participant A", "participant A as nonexistent")
        [issue] = self.verify("coordinator")["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("Unbound sequence participant", issue["message"])
