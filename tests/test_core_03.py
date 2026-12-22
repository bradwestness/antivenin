"""Tests for VerifiedMark Core 0.3, Report 0.3, and verifiedmark-python/0.2."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.verification import run

Z3 = shutil.which("z3")


class Core03Tests(unittest.TestCase):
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

    def check(self, spec: Path, *, proof: bool = True, functions: tuple[str, ...] | None = None):
        report = run([spec], proof=proof, z3=Z3 or "missing", functions=functions)
        self.assertEqual(validate_report(report), [], report)
        self.assertEqual(report["schema_version"], "verifiedmark-report/0.5")
        self.assertEqual(report["profile"], "verifiedmark-python/0.4")
        return report

    def test_report_v03_emits_structured_evidence_with_effective_policy_and_inputs(self):
        manifest = self.write(
            "_package.py.v.md",
            "# pkg\n\n## Permissions\n- Only: `pure`\n\n## Limits\n- Overflow: checked\n",
        )
        spec = self.write(
            "bounded.py.v.md",
            "# pkg/bounded\n\n"
            "## Behavior\n\n"
            "### `inc(x: int) -> int`\n"
            "- Given `0 <= x <= 10`\n"
            "- Returns `result == x + 1`\n\n"
            "| x | returns |\n| --- | --- |\n| 1 | 2 |\n",
        )
        source = self.write("bounded.py", "def inc(x: int) -> int:\n    return x + 1\n")

        if Z3:
            verified = self.check(spec, proof=True)
            self.assertTrue(verified["passed"], verified)
            [ev] = verified["evidence"]
            self.assertEqual(ev["spec"], "bounded.py.v.md")
            self.assertEqual(
                ev["spec_digest"], f"sha256:{hashlib.sha256(spec.read_bytes()).hexdigest()}"
            )
            self.assertEqual(ev["core"], "verifiedmark-core/0.5")
            self.assertEqual(ev["profile"], "verifiedmark-python/0.4")
            self.assertEqual(
                ev["effective_policy"],
                {
                    "permissions": {"mode": "only", "capabilities": ["pure"]},
                    "overflow": "checked",
                },
            )
            self.assertEqual(
                ev["checked_inputs"],
                {
                    "_package.py.v.md": f"sha256:{hashlib.sha256(manifest.read_bytes()).hexdigest()}",
                    "bounded.py": f"sha256:{hashlib.sha256(source.read_bytes()).hexdigest()}",
                },
            )
            self.assertTrue(ev["eligible"])

            # Prove-only reports must mark evidence ineligible.
            proved = self.check(spec, proof=True, functions=("inc",))
            self.assertTrue(proved["passed"])
            self.assertFalse(proved["evidence"][0]["eligible"])

        # Structural check reports must mark evidence ineligible.
        checked = self.check(spec, proof=False)
        self.assertTrue(checked["passed"])
        self.assertFalse(checked["evidence"][0]["eligible"])

    @unittest.skipUnless(Z3, "Z3 is required for fuzz execution")
    def test_fuzz_one_run_endpoint_rule_across_standard_generators(self):
        self.write(
            "fuzzers.py",
            "def id_int(x: int) -> int:\n    return x\n\n"
            "def id_bytes(b: bytes) -> bytes:\n    return b\n\n"
            "def id_str(s: str) -> str:\n    return s\n\n"
            "def buf_len(xs: list[int]) -> int:\n    return len(xs)\n",
        )
        base = (
            "# fuzzers\n\n## Permissions\n- Only: `pure`\n\n"
            "## Constants\n- `LO = 5`\n- `HI = 9`\n- `SAME = 5`\n\n"
            "## Behavior\n\n"
            "### `id_int(x: int) -> int`\n"
            "- Returns `result == x`\n\n"
            "### `id_bytes(b: bytes) -> bytes`\n"
            "- Returns `result == b`\n\n"
            "### `id_str(s: str) -> str`\n"
            "- Returns `result == s`\n\n"
            "### `buf_len(xs: list[int]) -> int`\n"
            "- Returns `result == len(xs)`\n"
        )
        # Distinct endpoints with 1 run must fail at parse.
        invalid_cases = (
            ("int literal", "#### Fuzz (1 runs, `x`: int(1..=2))\n- `id_int(x) == x`\n"),
            ("int constant", "#### Fuzz (1 runs, `x`: int(LO..=HI))\n- `id_int(x) == x`\n"),
            ("bytes varying", "#### Fuzz (1 runs, `b`: bytes(0..=4))\n- `id_bytes(b) == b`\n"),
            ("ascii varying", "#### Fuzz (1 runs, `s`: ascii(1..=3))\n- `id_str(s) == s`\n"),
            (
                "buf value varying",
                "#### Fuzz (1 runs, `xs`: buf(1..=1, LO..=HI))\n- `buf_len(xs) == 1`\n",
            ),
        )
        for label, block in invalid_cases:
            with self.subTest(case=label):
                spec = self.write("fuzzers.py.v.md", base + "\n" + block)
                report = self.check(spec)
                self.assertFalse(report["passed"])
                self.assertEqual(report["stage"], "parse")

        # Singleton ranges with 1 run and varying ranges with 2 runs must pass with exact run counts.
        valid_spec = self.write(
            "fuzzers.py.v.md",
            base
            + "\n#### Fuzz (1 runs, `x`: int(LO..=SAME))\n- `id_int(x) == 5`\n"
            + "\n#### Fuzz (1 runs, `b`: bytes(0..=0))\n- `len(id_bytes(b)) == 0`\n"
            + "\n#### Fuzz (1 runs, `xs`: buf(1..=1, SAME..=SAME))\n- `buf_len(xs) == 1`\n"
            + "\n#### Fuzz (2 runs, `x`: int(LO..=HI))\n- `id_int(x) == x`\n",
        )
        report = self.check(valid_spec)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["summary"]["fuzz_runs"], 5)

    def test_scoped_http_request_counts_and_advance_clock(self):
        self.write(
            "client.py",
            "from collections.abc import Callable\n\n\n"
            "def ping(\n"
            "    times: int,\n"
            "    *,\n"
            "    clock: Callable[[], int],\n"
            "    http_request: Callable[[str, str, bytes], bytes | None],\n"
            ") -> int:\n"
            "    now = clock()\n"
            "    if times == 0:\n"
            "        return now\n"
            "    if times == 1:\n"
            "        http_request('POST', 'https://api.example/charge', b'one')\n"
            "        return now\n"
            "    http_request('POST', 'https://api.example/charge', b'a')\n"
            "    http_request('POST', 'https://api.example/charge', b'b')\n"
            "    return now\n",
        )
        spec = self.write(
            "client.py.v.md",
            "# client\n\n"
            "## Permissions\n- Only: `clock, http`\n\n"
            "## Behavior\n\n"
            "### `ping(times: int, *, clock: Callable[[], int], "
            "http_request: Callable[[str, str, bytes], bytes | None]) -> int`\n\n"
            "#### Scenario: cumulative and last-call HTTP counts including timeouts\n"
            '- Given `clock = "2026-01-01T00:00:00Z"`\n'
            '- Given `http POST "https://api.example/charge" -> timeout`\n'
            "- When `ping(2)`\n"
            '- Then `http POST "https://api.example/charge" was called 2 times`\n'
            '- Then `http POST "https://api.example/charge" was called 2 times in last call`\n'
            "- When `advance_clock(5s)`\n"
            '- Then `http POST "https://api.example/charge" was called 2 times in last call`\n'
            '- Given `http POST "https://api.example/charge" -> 200 "ok"`\n'
            "- When `ping(1)`\n"
            '- Then `http POST "https://api.example/charge" was called 1 times in last call`\n'
            '- Then `http POST "https://api.example/charge" was called 3 times`\n'
            "- When `ping(0)`\n"
            '- Then `http POST "https://api.example/charge" was called 0 times in last call`\n'
            '- Then `http POST "https://api.example/charge" was called 3 times`\n',
        )
        report = self.check(spec)
        self.assertTrue(report["passed"], report)

        # Wrong in-last-call count fails at scenario with expected/actual witness.
        bad_count = self.write(
            "client.py.v.md",
            spec.read_text(encoding="utf-8").replace(
                "was called 1 times in last call", "was called 2 times in last call"
            ),
        )
        failed = self.check(bad_count)
        self.assertEqual(failed["stage"], "scenario")
        self.assertEqual(failed["diagnostics"][0]["witness"]["expected"], 2)
        self.assertEqual(failed["diagnostics"][0]["witness"]["actual"], 1)

        # Negative and non-integer HTTP counts are rejected at parse.
        for bad_n in ("-1", "1.5", "two"):
            with self.subTest(bad_n=bad_n):
                malformed = self.write(
                    "client.py.v.md",
                    spec.read_text(encoding="utf-8").replace(
                        "was called 2 times", f"was called {bad_n} times", 1
                    ),
                )
                self.assertEqual(self.check(malformed)["stage"], "parse")

    @unittest.skipUnless(Z3, "Z3 is required for precondition and proof soundness checks")
    def test_scenario_fails_with_settles_modeled_faults_and_rejects_unmodeled_errors(self):
        self.write(
            "billing.py",
            "from collections.abc import Callable\n\n\n"
            "def charge(\n"
            "    key: str,\n"
            "    amount: int,\n"
            "    *,\n"
            "    db_get: Callable[[str], bytes | None],\n"
            "    db_put: Callable[[str, bytes], None],\n"
            "    http_request: Callable[[str, str, bytes], bytes | None],\n"
            "    write_stdout: Callable[[bytes], None],\n"
            ") -> bytes:\n"
            "    order = db_get(key)\n"
            "    if order is None:\n"
            "        db_put('audit', b'missing')\n"
            "        raise KeyError('missing')\n"
            "    if amount <= 0:\n"
            "        write_stdout(b'bad-amount')\n"
            "        raise ValueError('amount')\n"
            "    reply = http_request('POST', 'https://pay.test/charge', order)\n"
            "    if reply is None:\n"
            "        db_put('audit', b'timeout')\n"
            "        raise RuntimeError('timeout')\n"
            "    db_put(key, b'paid')\n"
            "    return reply\n",
        )
        spec = self.write(
            "billing.py.v.md",
            "# billing\n\n"
            "## Permissions\n- Only: `db, http, io`\n\n"
            "## Behavior\n\n"
            "### `charge(key: str, amount: int, *, "
            "db_get: Callable[[str], bytes | None], "
            "db_put: Callable[[str, bytes], None], "
            "http_request: Callable[[str, str, bytes], bytes | None], "
            "write_stdout: Callable[[bytes], None]) -> bytes`\n\n"
            "#### Scenario: modeled faults settle and allow host checks and continuation\n"
            '- Given `db["ord1"] = "open"`\n'
            '- Given `http POST "https://pay.test/charge" -> timeout`\n'
            '- When `charge("missing", 10)`\n'
            "- Then `fails with 'key_error'`\n"
            '- Then `db["audit"] == "missing"`\n'
            '- When `charge("ord1", 0)`\n'
            '- Then `fails with "value_error"`\n'
            '- Then `stdout == "bad-amount"`\n'
            '- When `charge("ord1", 50)`\n'
            '- Then `fails with "runtime_error"`\n'
            '- Then `db["audit"] == "timeout"`\n'
            '- Then `http POST "https://pay.test/charge" was called 1 times in last call`\n'
            '- Given `http POST "https://pay.test/charge" -> 200 "charged"`\n'
            '- When `charge("ord1", 50)`\n'
            '- Then `returns == "charged"`\n'
            '- Then `db["ord1"] == "paid"`\n'
            '- Then `http POST "https://pay.test/charge" was called 2 times`\n',
        )
        report = self.check(spec)
        self.assertTrue(report["passed"], report)

        # Unregistered HTTP response (unresolved effect) MUST NOT satisfy fails with.
        unregistered = self.write(
            "billing.py.v.md",
            "# billing\n\n"
            "## Permissions\n- Only: `db, http, io`\n\n"
            "## Behavior\n\n"
            "### `charge(key: str, amount: int, *, "
            "db_get: Callable[[str], bytes | None], "
            "db_put: Callable[[str, bytes], None], "
            "http_request: Callable[[str, str, bytes], bytes | None], "
            "write_stdout: Callable[[bytes], None]) -> bytes`\n\n"
            "#### Scenario: unresolved effect cannot match fails with\n"
            '- Given `db["ord1"] = "open"`\n'
            '- When `charge("ord1", 50)`\n'
            '- Then `fails with "runtime_error"`\n',
        )
        bad_eff = self.check(unregistered)
        self.assertEqual(bad_eff["stage"], "scenario")
        self.assertIn("no registered response", bad_eff["diagnostics"][0]["message"])

        # Violated Given precondition MUST NOT satisfy fails with.
        self.write(
            "guarded.py",
            "def positive(x: int) -> int:\n"
            "    if x <= 0:\n"
            "        raise ValueError('bad')\n"
            "    return x\n",
        )
        precond_spec = self.write(
            "guarded.py.v.md",
            "# guarded\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `positive(x: int) -> int`\n"
            "- Given `x > 0`\n"
            "- Returns `result == x`\n\n"
            "#### Scenario: precondition violation cannot satisfy fails with\n"
            "- When `positive(0)`\n"
            '- Then `fails with "value_error"`\n',
        )
        bad_pre = self.check(precond_spec)
        self.assertEqual(bad_pre["stage"], "scenario")
        self.assertIn("Given preconditions", bad_pre["diagnostics"][0]["message"])

        # Reachable raise cannot vacuously satisfy a Returns postcondition (fails at proof).
        vacuous_spec = self.write(
            "guarded.py.v.md",
            "# guarded\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `positive(x: int) -> int`\n"
            "- Returns `result == x`\n",
        )
        self.assertEqual(self.check(vacuous_spec)["stage"], "proof")

        # Malformed fails with rejected at parse.
        for bad_clause in ("fails", "fails with", "fails with value_error", 'fails with ""'):
            with self.subTest(bad_clause=bad_clause):
                malformed = self.write(
                    "guarded.py.v.md",
                    "# guarded\n\n## Permissions\n- Only: `pure`\n\n"
                    "## Behavior\n\n### `positive(x: int) -> int`\n\n"
                    f"#### Scenario: bad\n- When `positive(1)`\n- Then `{bad_clause}`\n",
                )
                self.assertEqual(self.check(malformed)["stage"], "parse")

    @unittest.skipUnless(Z3, "Z3 is required for simulation expression evaluation")
    def test_simulate_let_evaluates_once_per_seed_and_rejects_invalid_bindings(self):
        self.write(
            "counter.py",
            "from collections.abc import Callable\n\n\n"
            "def bump(*, load: Callable[[int], int | None], store: Callable[[int, int], None]) -> int:\n"
            "    cur = load(0)\n"
            "    nxt = 1 if cur is None else cur + 1\n"
            "    store(0, nxt)\n"
            "    return nxt\n",
        )
        spec = self.write(
            "counter.py.v.md",
            "# counter\n\n"
            "## Permissions\n- Only: `db`\n\n"
            "## Behavior\n\n"
            "### `bump(*, load: Callable[[int], int | None], store: Callable[[int, int], None]) -> int`\n\n"
            "#### Simulate (4 seeds, seed_start: 10)\n"
            "- Given `db[0] = 0`\n"
            "- `let first = bump()`\n"
            "- `let second = bump()`\n"
            "- `first == 1`\n"
            "- `first + 0 == 1`\n"
            "- `second == 2`\n"
            "- `second - first == 1`\n",
        )
        report = self.check(spec)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["summary"]["simulations_run"], 4)

        # Given after let must fail at parse.
        given_after_let = self.write(
            "counter.py.v.md",
            "# counter\n\n## Permissions\n- Only: `db`\n\n## Behavior\n\n"
            "### `bump(*, load: Callable[[int], int | None], store: Callable[[int, int], None]) -> int`\n\n"
            "#### Simulate (2 seeds, seed_start: 1)\n"
            "- `let first = bump()`\n"
            "- Given `db[0] = 0`\n"
            "- `first == 1`\n",
        )
        self.assertEqual(self.check(given_after_let)["stage"], "parse")

        # Duplicate let and let result must fail at parse.
        for bad_block in (
            "- `let result = bump()`\n- `result == 1`\n",
            "- `let x = bump()`\n- `let x = bump()`\n- `x == 1`\n",
        ):
            with self.subTest(bad_block=bad_block):
                bad_spec = self.write(
                    "counter.py.v.md",
                    "# counter\n\n## Permissions\n- Only: `db`\n\n## Behavior\n\n"
                    "### `bump(*, load: Callable[[int], int | None], store: Callable[[int, int], None]) -> int`\n\n"
                    "#### Simulate (2 seeds, seed_start: 1)\n" + bad_block,
                )
                self.assertEqual(self.check(bad_spec)["stage"], "parse")

    @unittest.skipUnless(Z3, "Z3 is required for multi-module sequence tests")
    def test_sequence_explicit_actor_participants_and_ambiguous_target_rejection(self):
        self.write(
            "a/worker.py.v.md",
            "# a/worker\n\n## Permissions\n- Only: `pure`\n\n"
            '## Behavior\n\n### `tag() -> str`\n- Returns `result == "a"`\n',
        )
        self.write("a/worker.py", "def tag() -> str:\n    return 'a'\n")
        self.write(
            "b/worker.py.v.md",
            "# b/worker\n\n## Permissions\n- Only: `pure`\n\n"
            '## Behavior\n\n### `tag() -> str`\n- Returns `result == "b"`\n',
        )
        self.write("b/worker.py", "def tag() -> str:\n    return 'b'\n")
        self.write("runner.py", "def tag() -> str:\n    return 'local'\n")

        # Explicit actor/participant bindings with an unbound external actor pass.
        good = self.write(
            "runner.py.v.md",
            "# app/runner\n\n## Permissions\n- Only: `pure`\n\n"
            "## Imports\n"
            "- `wa` from `a/worker.py.v.md`\n"
            "- `wb` from `b/worker.py.v.md`\n\n"
            '## Behavior\n\n### `tag() -> str`\n- Returns `result == "local"`\n\n'
            "## Sequence: actor and participant bindings\n"
            "```mermaid\n"
            "sequenceDiagram\n"
            "  actor Caller\n"
            "  participant First as a/worker\n"
            "  actor Second as b/worker\n"
            "  Caller->>First: tag()\n"
            '  First-->>Caller: "a"\n'
            "  Caller->>Second: tag()\n"
            '  Second-->>Caller: "b"\n'
            "```\n",
        )
        self.assertTrue(self.check(good)["passed"])

        # Ambiguous basename `as worker` (matches both a/worker and b/worker) fails at dependencies.
        ambiguous = self.write(
            "runner.py.v.md",
            good.read_text(encoding="utf-8").replace("First as a/worker", "First as worker"),
        )
        amb_report = self.check(ambiguous)
        self.assertEqual(amb_report["stage"], "dependencies")
        self.assertIn("Ambiguous", amb_report["diagnostics"][0]["message"])

        # Duplicate actor/participant alias fails at parse.
        dup = self.write(
            "runner.py.v.md",
            good.read_text(encoding="utf-8").replace(
                "actor Second as b/worker", "actor First as b/worker"
            ),
        )
        self.assertEqual(self.check(dup)["stage"], "parse")
