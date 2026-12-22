"""Tests for VerifiedMark Core 0.5, Report 0.5, AST 0.5, and verifiedmark-python/0.4."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.oracle import Oracle
from antivenin.verification import run

Z3 = shutil.which("z3")


class Core05Tests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "pyproject.toml").touch()

    def write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def check(self, spec: Path, *, proof: bool = True, attestations: Path | None = None) -> dict:
        report = run([spec], proof=proof, z3=Z3 or "missing", attestations=attestations)
        self.assertEqual(validate_report(report), [], report)
        self.assertEqual(report["schema_version"], "verifiedmark-report/0.5")
        self.assertEqual(report["profile"], "verifiedmark-python/0.4")
        return report

    def test_unchecked_directive_validation_ast_and_summary(self):
        self.write(
            "shim.py",
            "def raw_id(x: int) -> int:\n    return x\n\n"
            "def checked_inc(x: int) -> int:\n    return x + 1\n",
        )
        valid_md = (
            "# shim\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `raw_id(x: int) -> int`\n"
            "- Unchecked: `FFI shim awaiting contract`\n\n"
            "### `checked_inc(x: int) -> int`\n"
            "- Returns `result == x + 1`\n"
        )
        spec = self.write("shim.py.v.md", valid_md)

        # AST 0.5 serialization via MCP oracle includes unchecked_reason.
        oracle = Oracle(self.root, Z3 or "missing")
        ast_out = oracle.call_tool("verifiedmark_parse", {"path": spec.name})
        self.assertTrue(ast_out["passed"], ast_out)
        self.assertEqual(ast_out["schema_version"], "verifiedmark-ast/0.5")
        self.assertEqual(ast_out["profile"], "verifiedmark-python/0.4")
        fns = {fn["name"]: fn for fn in ast_out["spec"]["functions"]}
        self.assertEqual(fns["raw_id"]["unchecked_reason"], "FFI shim awaiting contract")
        self.assertNotIn("unchecked_reason", fns["checked_inc"])

        if Z3:
            report = self.check(spec)
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["summary"]["unchecked_exports"], 1)
            self.assertEqual(report["summary"]["stub_checks"], {"count": 1, "total": 1})
            self.assertEqual(report["evidence"][0]["core"], "verifiedmark-core/0.5")
            self.assertEqual(report["evidence"][0]["profile"], "verifiedmark-python/0.4")

        # Invalid - Unchecked: forms must fail at parse.
        invalid_bodies = (
            ("empty backticks", "- Unchecked: ``"),
            ("whitespace only", "- Unchecked: `   `"),
            ("unbackticked", "- Unchecked: plain reason"),
            ("missing colon", "- Unchecked `reason`"),
            ("duplicate", "- Unchecked: `one`\n- Unchecked: `two`"),
        )
        for label, body in invalid_bodies:
            with self.subTest(case=label):
                bad = self.write(
                    "bad_unchecked.py.v.md",
                    "# bad\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n"
                    f"### `f(x: int) -> int`\n{body}\n",
                )
                report = self.check(bad, proof=False)
                self.assertEqual(report["stage"], "parse")

        # - Unchecked: on Interface or Tests must fail at parse.
        for section, sig in (("Interface", "f(x: int) -> int"), ("Tests", "t() -> bool")):
            with self.subTest(section=section):
                bad = self.write(
                    f"bad_{section.lower()}.py.v.md",
                    f"# bad\n\n## Permissions\n- Only: `pure`\n\n## {section}\n\n"
                    f"### `{sig}`\n- Unchecked: `not allowed here`\n",
                )
                report = self.check(bad, proof=False)
                self.assertEqual(report["stage"], "parse")

    def test_no_silent_prose_and_balanced_bool_examples(self):
        self.write("flags.py", "def is_ok(x: int) -> bool:\n    return x > 0\n")

        # Silent prose (no postcondition, check, diagram, or - Unchecked) rejected at parse.
        prose = self.write(
            "flags.py.v.md",
            "# flags\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n"
            "### `is_ok(x: int) -> bool`\n\nChecks if x is positive.\n",
        )
        self.assertEqual(self.check(prose, proof=False)["stage"], "parse")

        # Given-only without postcondition or checks rejected at parse.
        given_only = self.write(
            "flags.py.v.md",
            "# flags\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n"
            "### `is_ok(x: int) -> bool`\n- Given `x >= -10`\n",
        )
        self.assertEqual(self.check(given_only, proof=False)["stage"], "parse")

        # Unbalanced bool concrete-only examples (table true-only, false-only, constant true-only).
        unbalanced_cases = (
            ("table true only", "| x | returns |\n| --- | --- |\n| 1 | true |\n| 2 | true |\n"),
            ("table false only", "| x | returns |\n| --- | --- |\n| 0 | false |\n"),
            ("case true only", "#### Case: pos\n- `x`: `1`\n- `returns`: `true`\n"),
            (
                "constant true only",
                "| x | returns |\n| --- | --- |\n| 1 | YES |\n",
            ),
        )
        for label, body in unbalanced_cases:
            with self.subTest(case=label):
                spec = self.write(
                    "flags.py.v.md",
                    "# flags\n\n## Permissions\n- Only: `pure`\n\n"
                    "## Constants\n- `YES = true`\n\n## Behavior\n\n"
                    f"### `is_ok(x: int) -> bool`\n\n{body}",
                )
                self.assertEqual(self.check(spec, proof=False)["stage"], "parse")

        # Balanced bool concrete-only table passes parse, scenario, and vacuity.
        balanced = self.write(
            "flags.py.v.md",
            "# flags\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n"
            "### `is_ok(x: int) -> bool`\n\n"
            "| x | returns |\n| --- | --- |\n| 1 | true |\n| 0 | false |\n",
        )
        if Z3:
            report = self.check(balanced)
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["summary"]["stub_checks"], {"count": 1, "total": 1})

    @unittest.skipUnless(Z3, "Z3 is required for quantifier and permutation SMT proofs")
    def test_exists_count_and_permutation_smt_and_validation(self):
        # 1. exists: prove & refute, plus empty range.
        self.write(
            "quant.py",
            "def has_zero_pair(xs: list[int]) -> bool:\n"
            "    return xs[0] == 0 or xs[1] == 0\n\n"
            "def count_pos_triple(xs: list[int]) -> int:\n"
            "    c = 0\n"
            "    if xs[0] > 0:\n"
            "        c = c + 1\n"
            "    if xs[1] > 0:\n"
            "        c = c + 1\n"
            "    if xs[2] > 0:\n"
            "        c = c + 1\n"
            "    return c\n\n"
            "def swap_pair(xs: list[int]) -> list[int]:\n"
            "    return [xs[1], xs[0]]\n\n"
            "def keep_text(s: str) -> str:\n"
            "    return s\n",
        )
        spec = self.write(
            "quant.py.v.md",
            "# quant\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n"
            "### `has_zero_pair(xs: list[int]) -> bool`\n"
            "- Given `len(xs) == 2`\n"
            "- Returns `result == exists(i, 0, 2, load(xs, i) == 0)`\n"
            "- Returns `not exists(i, 0, 0, true)`\n\n"
            "### `count_pos_triple(xs: list[int]) -> int`\n"
            "- Given `len(xs) == 3`\n"
            "- Returns `result == count(i, 0, 3, load(xs, i) > 0)`\n"
            "- Returns `0 <= count(i, 0, len(xs), load(xs, i) > 0) <= len(xs)`\n"
            "- Returns `count(i, 3, 1, true) == 0`\n\n"
            "### `swap_pair(xs: list[int]) -> list[int]`\n"
            "- Given `len(xs) == 2`\n"
            "- Returns `permutation(xs, result)`\n\n"
            "#### Fuzz (3 runs, `xs`: buf(2..=2, 0..=5))\n"
            "- `permutation(xs, swap_pair(xs))`\n"
            "- `count(i, 0, 2, load(swap_pair(xs), i) >= 0) == 2`\n\n"
            "### `keep_text(s: str) -> str`\n"
            "- Returns `permutation(s, result) and result == s`\n",
        )
        report = self.check(spec)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["summary"]["proofs_proved"], 4)
        self.assertEqual(report["summary"]["fuzz_runs"], 3)

        # Buggy swap [xs[0], xs[0]] violates permutation(xs, result) at proof.
        self.write(
            "buggy_perm.py",
            "def swap_pair(xs: list[int]) -> list[int]:\n    return [xs[0], xs[0]]\n",
        )
        buggy = self.write(
            "buggy_perm.py.v.md",
            "# buggy_perm\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n"
            "### `swap_pair(xs: list[int]) -> list[int]`\n"
            "- Given `len(xs) == 2`\n"
            "- Returns `permutation(xs, result)`\n",
        )
        bad_perm = self.check(buggy)
        self.assertEqual(bad_perm["stage"], "proof")
        self.assertEqual(bad_perm["diagnostics"][0]["witness"]["kind"], "smt")

        # Out-of-bounds access inside exists is caught at proof.
        self.write("oob.py", "def f(xs: list[int]) -> bool:\n    return True\n")
        oob = self.write(
            "oob.py.v.md",
            "# oob\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n"
            "### `f(xs: list[int]) -> bool`\n"
            "- Given `len(xs) == 1`\n"
            "- Returns `exists(i, 0, 2, load(xs, i) == 0)`\n",
        )
        self.assertEqual(self.check(oob)["stage"], "proof")

        # Invalid arity / reserved binder rejected at parse.
        invalid_contracts = (
            "exists(i, 0, 2)",
            "exists(result, 0, 2, true)",
            "count(i, 0, 2)",
            "count(result, 0, 2, true)",
            "permutation(xs)",
            "permutation(xs, xs, xs)",
        )
        for expr in invalid_contracts:
            with self.subTest(expr=expr):
                bad = self.write(
                    "bad_prim.py.v.md",
                    "# bad_prim\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n"
                    f"### `f(xs: list[int]) -> bool`\n- Returns `{expr}`\n",
                )
                self.assertEqual(self.check(bad, proof=False)["stage"], "parse")

    @unittest.skipUnless(Z3, "Z3 is required for Stage 10 vacuity checks")
    def test_stage_10_vacuity_and_expect_failure(self):
        cases = (
            (
                "vacuous bool",
                "def f(x: int) -> bool:\n    return x > 0\n",
                "### `f(x: int) -> bool`\n- Returns `result == true or result == false`\n",
                True,
            ),
            (
                "one-sided bool contract",
                "def f(x: int) -> bool:\n    return True\n",
                "### `f(x: int) -> bool`\n- Returns `result == true`\n",
                True,
            ),
            (
                "vacuous int",
                "def f(x: int) -> int:\n    return x + 1\n",
                "### `f(x: int) -> int`\n- Given `x >= 0`\n- Returns `result >= 0`\n",
                0,
            ),
            (
                "vacuous str",
                "def f(s: str) -> str:\n    return s + '!'\n",
                "### `f(s: str) -> str`\n- Given `is_ascii(s)`\n- Returns `is_ascii(result)`\n",
                "",
            ),
            (
                "vacuous bytes",
                "def f(b: bytes) -> bytes:\n    return b + b'!'\n",
                "### `f(b: bytes) -> bytes`\n- Returns `len(result) >= 0`\n",
                "",
            ),
        )
        for label, code, behavior, expected_stub in cases:
            with self.subTest(case=label):
                self.write("vac.py", code)
                spec = self.write(
                    "vac.py.v.md",
                    f"# vac\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n{behavior}",
                )
                failed = self.check(spec)
                self.assertFalse(failed["passed"])
                self.assertEqual(failed["stage"], "vacuity")
                [diag] = failed["diagnostics"]
                self.assertEqual(diag["witness"]["kind"], "vacuity")
                self.assertEqual(diag["witness"]["actual"], expected_stub)
                self.assertEqual(failed["summary"]["stub_checks"], {"count": 0, "total": 1})

                # Expect Failure with Stage: vacuity passes!
                expected_fail = self.write(
                    "vac.py.v.md",
                    f"# vac\n\n## Permissions\n- Only: `pure`\n\n"
                    f"## Expect Failure\n- Stage: `vacuity`\n\n## Behavior\n\n{behavior}",
                )
                ok = self.check(expected_fail)
                self.assertTrue(ok["passed"], ok)
                self.assertEqual(ok["extensions"]["expected_failures"], 1)

    @unittest.skipUnless(Z3, "Z3 is required for federation tests")
    def test_federation_accepts_v03_v04_and_v05_receipts(self):
        import hashlib

        foreign = self.write(
            "fee.rs.v.md",
            "# rust/fee\n\n## Permissions\n- Only: `pure`\n\n## Behavior\n\n"
            "### `calc(n: i64) -> i64`\n- Given `0 <= n <= 100`\n- Returns `result == n + 1`\n",
        )
        raw = foreign.read_bytes()
        digest = f"sha256:{hashlib.sha256(raw).hexdigest()}"
        self.write(
            "use_fee.py", "import fee\n\n\ndef calc(n: int) -> int:\n    return fee.calc(n)\n"
        )
        consumer = self.write(
            "use_fee.py.v.md",
            "# py/use_fee\n\n## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `fee` from `fee.rs.v.md` (allow: `pure`)\n\n"
            "## Behavior\n\n### `calc(n: int) -> int`\n"
            "- Given `0 <= n <= 100`\n- Returns `result == n + 1`\n",
        )
        for schema, core, profile in (
            ("verifiedmark-report/0.3", "verifiedmark-core/0.3", "verifiedmark-rust/0.3"),
            ("verifiedmark-report/0.4", "verifiedmark-core/0.4", "verifiedmark-rust/0.4"),
            ("verifiedmark-report/0.5", "verifiedmark-core/0.5", "verifiedmark-rust/0.5"),
        ):
            with self.subTest(schema=schema):
                receipt = {
                    "schema_version": schema,
                    "profile": profile,
                    "tool": {"name": "plimsoll", "version": "0.5.0"},
                    "passed": True,
                    "stage": "ok",
                    "message": "ok",
                    "summary": {"specs_checked": 1, "proofs_proved": 1},
                    "diagnostics": [],
                    "digests": {"fee.rs.v.md": digest},
                    "evidence": [
                        {
                            "spec": "fee.rs.v.md",
                            "spec_digest": digest,
                            "core": core,
                            "profile": profile,
                            "effective_policy": {
                                "permissions": {"mode": "only", "capabilities": ["pure"]},
                                "overflow": "unbounded",
                            },
                            "checked_inputs": {"fee.rs.v.md": digest},
                            "eligible": True,
                        }
                    ],
                }
                bundle = self.write(
                    "receipts.json", json.dumps([{"spec": "fee.rs.v.md", "report": receipt}])
                )
                report = self.check(consumer, attestations=bundle)
                self.assertTrue(report["passed"], report)
