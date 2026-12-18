"""Host string semantics and confined typed file fixtures."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import check_module, run, run_examples

HEADER = Path(__file__).resolve().parents[1] / "examples/files"
Z3 = shutil.which("z3")


class SequenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.spec = self.path / "header.py.v.md"
        self.impl = self.path / "header.py"
        shutil.copytree(HEADER, self.path, dirs_exist_ok=True)

    def test_binary_case_reads_the_exact_payload(self):
        checked, issues = check_module(self.spec)
        self.assertEqual(issues, [])
        self.assertEqual(checked.examples[0].inputs["payload"], b"VM\x00\xff")
        self.assertEqual(checked.examples[2].inputs["payload"], b"VM header\nwith a second line")
        self.assertEqual(checked.examples[3].inputs["payload"], b"")
        self.assertEqual(run_examples(checked), (4, None))

    def test_file_fixture_cannot_escape_through_symlink(self):
        outside = self.path.with_name(self.path.name + "-outside")
        outside.write_bytes(b"VM")
        self.addCleanup(outside.unlink)
        fixture = self.path / "fixtures/header.bin"
        fixture.unlink()
        fixture.symlink_to(outside)
        report = run([self.spec], proof=False)
        self.assertEqual(report["stage"], "parse")
        self.assertIn("unsafe", report["diagnostics"][0]["message"])

    @unittest.skipUnless(Z3, "Z3 is required for proof witnesses")
    def test_binary_witness_is_decoded_into_byte_values(self):
        self.impl.write_text(self.impl.read_text().replace("payload.startswith(prefix)", "False"))
        report = run([self.spec], proof=True, z3=Z3)
        self.assertEqual(validate_report(report), [])
        [issue] = report["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        inputs = issue["witness"]["inputs"]
        self.assertTrue(bytes(inputs["payload"]).startswith(bytes(inputs["prefix"])))
        json.dumps(report)

    @unittest.skipUnless(Z3, "Z3 is required for exact string semantics")
    def test_python_length_counts_unicode_code_points(self):
        self.spec.write_text(
            "# length\n## Permissions\n- Only: `pure`\n"
            "## Behavior\n### `length(text: string) -> int`\n- Returns `result == len(text)`\n"
            '| text | returns |\n| --- | --- |\n| "é🐍" | 2 |\n'
        )
        self.impl.write_text("def length(text: str) -> int:\n    return len(text)\n")
        self.assertTrue(run([self.spec], proof=True, z3=Z3)["passed"])
