"""Foreign specification attestations, orchestrator bundles, and assume-guarantee proofs."""

import hashlib
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from blake3 import blake3
from verifiedmark import validate_report

from antivenin.cli import main
from antivenin.verification import run

Z3 = shutil.which("z3")


def _digest(raw: bytes, algorithm: str = "sha256") -> str:
    if algorithm == "blake3":
        return f"blake3:{blake3(raw).hexdigest()}"
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def _receipt(
    spec_key: str,
    raw: bytes,
    profile: str,
    *,
    checked_inputs: dict[str, bytes] | None = None,
    overflow: str = "unbounded",
    capabilities: list[str] | None = None,
    eligible: bool = True,
    core: str = "verifiedmark-core/0.3",
    tool_name: str = "custom-verifier",
    algorithm: str = "sha256",
    passed: bool = True,
    stage: str = "ok",
    extensions: dict | None = None,
) -> dict:
    spec_digest = _digest(raw, algorithm)
    inputs = (
        {k: _digest(v, algorithm) for k, v in checked_inputs.items()}
        if checked_inputs is not None
        else {spec_key: spec_digest}
    )
    report: dict = {
        "schema_version": "verifiedmark-report/0.3",
        "profile": profile,
        "tool": {"name": tool_name, "version": "1.0.0"},
        "passed": passed,
        "stage": stage,
        "message": "Verified 1 spec(s).",
        "summary": {
            "specs_checked": 1,
            "proofs_proved": 1,
            "proofs_cached": 0,
            "examples_checked": 0,
            "state_machines_verified": 0,
            "fuzz_runs": 0,
            "simulations_run": 0,
        },
        "diagnostics": [],
        "digests": {spec_key: spec_digest},
        "evidence": [
            {
                "spec": spec_key,
                "spec_digest": spec_digest,
                "core": core,
                "profile": profile,
                "effective_policy": {
                    "permissions": {
                        "mode": "only",
                        "capabilities": capabilities or ["pure"],
                    },
                    "overflow": overflow,
                },
                "checked_inputs": inputs,
                "eligible": eligible,
            }
        ],
    }
    if extensions is not None:
        report["extensions"] = extensions
    return report


@unittest.skipUnless(Z3, "Z3 is required for assume-guarantee foreign proofs")
class FederationTests(unittest.TestCase):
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

    def check(self, spec: Path, *, attestations: Path | None = None) -> dict:
        report = run([spec], proof=True, z3=Z3, attestations=attestations)
        self.assertEqual(validate_report(report), [])
        return report

    def test_cli_attestations_bundle_supports_assume_guarantee_foreign_calls(self):
        foreign = self.write(
            "pricing.trn.v.md",
            "# wasm/pricing\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `fee(cents: i64) -> i64`\n"
            "- Given `0 <= cents <= 100000`\n"
            "- When `cents == 0`, returns `result == 0`\n"
            "- When `cents > 0`, returns `result == cents + 5`\n",
        )
        foreign_src = self.write(".trn/pricing.trn", "(module pricing)\n")
        consumer = self.write(
            "consumer.py.v.md",
            "# py/consumer\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `pricing` from `pricing.trn.v.md` (allow: `pure`)\n\n"
            "## Behavior\n\n"
            "### `total(cents: int) -> int`\n"
            "- Given `0 <= cents <= 100000`\n"
            "- When `cents == 0`, returns `result == 0`\n"
            "- When `cents > 0`, returns `result == cents + 5`\n",
        )
        self.write(
            "consumer.py",
            "import pricing\n\n\ndef total(cents: int) -> int:\n    return pricing.fee(cents)\n",
        )
        receipt = _receipt(
            "pricing.trn.v.md",
            foreign.read_bytes(),
            "verifiedmark-wasm/0.3",
            checked_inputs={".trn/pricing.trn": foreign_src.read_bytes()},
            tool_name="custom-wasm-prover",
            algorithm="blake3",
        )
        bundle = self.write(
            "receipts.json", json.dumps([{"spec": "pricing.trn.v.md", "report": receipt}])
        )

        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(["verify", "--json", "--attestations", str(bundle), str(consumer)])
        self.assertEqual(code, 0)
        report = json.loads(buffer.getvalue())
        self.assertEqual(validate_report(report), [])
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["schema_version"], "verifiedmark-report/0.5")
        self.assertEqual(report["summary"]["proofs_proved"], 1)
        self.assertTrue(report["evidence"][0]["eligible"])

        # Without the bundle (and no sidecar), verification fails closed at dependencies.
        missing = self.check(consumer)
        self.assertEqual(missing["stage"], "dependencies")

        # Stale checked_inputs bytes invalidate the receipt at dependencies.
        foreign_src.write_text("(module pricing-edited)\n", encoding="utf-8")
        stale_input = self.check(consumer, attestations=bundle)
        self.assertEqual(stale_input["stage"], "dependencies")
        self.assertIn("Checked input digest differs", stale_input["diagnostics"][0]["message"])
        foreign_src.write_text("(module pricing)\n", encoding="utf-8")

        # Stale spec bytes invalidate the receipt digest.
        foreign.write_text(foreign.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        stale = self.check(consumer, attestations=bundle)
        self.assertEqual(stale["stage"], "dependencies")
        self.assertIn("digest differs", stale["diagnostics"][0]["message"])

    def test_foreign_call_checks_given_and_prevents_overstrong_assumptions(self):
        foreign = self.write(
            "quote.go.v.md",
            "# go/quote\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `markup(cents: i32) -> i32`\n"
            "- Given `cents >= 10`\n"
            "- Returns `result > cents`\n",
        )
        receipt = _receipt("quote.go.v.md", foreign.read_bytes(), "verifiedmark-go/0.2")
        bundle = self.write(
            "receipts.json", json.dumps([{"spec": "quote.go.v.md", "report": receipt}])
        )
        self.write(
            "buyer.py",
            "import quote\n\n\ndef buy(cents: int) -> int:\n    return quote.markup(cents)\n",
        )

        # Missing upper i32 bound fails at proof with a 32-bit width check.
        unbounded = self.write(
            "buyer.py.v.md",
            "# py/buyer\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `quote` from `quote.go.v.md` (allow: `pure`)\n\n"
            "## Behavior\n\n"
            "### `buy(cents: int) -> int`\n"
            "- Given `cents >= 10`\n"
            "- Returns `result > cents`\n",
        )
        [issue] = self.check(unbounded, attestations=bundle)["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertIn("32-bit", issue["message"])

        # Fits in i32, but violates the foreign callee's Given precondition.
        weak_given = self.write(
            "buyer.py.v.md",
            "# py/buyer\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `quote` from `quote.go.v.md` (allow: `pure`)\n\n"
            "## Behavior\n\n"
            "### `buy(cents: int) -> int`\n"
            "- Given `0 <= cents <= 1000`\n"
            "- Returns `result > cents`\n",
        )
        [issue] = self.check(weak_given, attestations=bundle)["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertIn("Given", issue["message"])
        self.assertLess(issue["witness"]["inputs"]["cents"], 10)

        # Relying on a stronger return value than the foreign contract fails at proof.
        overstrong = self.write(
            "buyer.py.v.md",
            "# py/buyer\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `quote` from `quote.go.v.md` (allow: `pure`)\n\n"
            "## Behavior\n\n"
            "### `buy(cents: int) -> int`\n"
            "- Given `10 <= cents <= 1000`\n"
            "- Returns `result == cents + 1`\n",
        )
        [issue] = self.check(overstrong, attestations=bundle)["diagnostics"]
        self.assertEqual(issue["stage"], "proof")
        self.assertIn("postcondition", issue["message"])

        # Satisfying Given + i32 bounds and relying only on Returns passes.
        sound = self.write(
            "buyer.py.v.md",
            "# py/buyer\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `quote` from `quote.go.v.md` (allow: `pure`)\n\n"
            "## Behavior\n\n"
            "### `buy(cents: int) -> int`\n"
            "- Given `10 <= cents <= 1000`\n"
            "- Returns `result > cents`\n",
        )
        self.assertTrue(self.check(sound, attestations=bundle)["passed"])

    def test_recognizes_all_foreign_profiles_with_any_tool_name(self):
        profiles = (
            ("mod.rs.v.md", "verifiedmark-rust/0.3"),
            ("mod.cs.v.md", "verifiedmark-dotnet/0.3"),
            ("mod.wasm.v.md", "verifiedmark-wasm/0.3"),
            ("mod.trn.v.md", "verifiedmark-wasm/0.3"),
            ("mod.go.v.md", "verifiedmark-go/0.2"),
            ("mod.ts.v.md", "verifiedmark-ts/0.2"),
        )
        for filename, profile_id in profiles:
            with self.subTest(filename=filename, profile_id=profile_id):
                foreign = self.write(
                    f"sub/{filename}",
                    f"# ext/{filename.split('.')[1]}\n\n"
                    "## Permissions\n- Only: `pure`\n\n"
                    "## Behavior\n\n"
                    "### `inc(n: i64) -> i64`\n"
                    "- Given `0 <= n <= 100`\n"
                    "- Returns `result == n + 1`\n",
                )
                receipt = _receipt(
                    f"sub/{filename}",
                    foreign.read_bytes(),
                    profile_id,
                    tool_name="third-party-checker",
                )
                bundle = self.write(
                    "receipts.json", json.dumps([{"spec": f"sub/{filename}", "report": receipt}])
                )
                consumer = self.write(
                    "use.py.v.md",
                    "# py/use\n\n"
                    "## Permissions\n- Only: `pure`\n\n"
                    f"## Imports\n- `ext` from `sub/{filename}` (allow: `pure`)\n\n"
                    "## Behavior\n\n"
                    "### `call(n: int) -> int`\n"
                    "- Given `0 <= n <= 100`\n"
                    "- Returns `result == n + 1`\n",
                )
                self.write(
                    "use.py",
                    "import ext\n\n\ndef call(n: int) -> int:\n    return ext.inc(n)\n",
                )
                report = self.check(consumer, attestations=bundle)
                self.assertTrue(report["passed"], report)

    def test_rejects_partial_ineligible_policy_mismatch_and_v02_receipts(self):
        foreign = self.write(
            "service.ts.v.md",
            "# ts/service\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `ok(n: i64) -> bool`\n"
            "- Returns `result == (n >= 0)`\n",
        )
        consumer = self.write(
            "app.py.v.md",
            "# py/app\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `service` from `service.ts.v.md` (allow: `pure`)\n\n"
            "## Behavior\n\n"
            "### `check_ok(n: int) -> bool`\n"
            "- Given `-10 <= n <= 10`\n"
            "- Returns `result == (n >= 0)`\n",
        )
        self.write(
            "app.py",
            "import service\n\n\ndef check_ok(n: int) -> bool:\n    return service.ok(n)\n",
        )
        raw = foreign.read_bytes()
        bad_receipts = [
            (
                "mode check",
                _receipt(
                    "service.ts.v.md", raw, "verifiedmark-ts/0.2", extensions={"mode": "check"}
                ),
            ),
            (
                "mode prove",
                _receipt(
                    "service.ts.v.md", raw, "verifiedmark-ts/0.2", extensions={"mode": "prove"}
                ),
            ),
            (
                "partial conformance",
                _receipt(
                    "service.ts.v.md",
                    raw,
                    "verifiedmark-ts/0.2",
                    extensions={"core_conformance": "partial"},
                ),
            ),
            (
                "ineligible evidence",
                _receipt("service.ts.v.md", raw, "verifiedmark-ts/0.2", eligible=False),
            ),
            (
                "old core",
                _receipt(
                    "service.ts.v.md", raw, "verifiedmark-ts/0.2", core="verifiedmark-core/0.2"
                ),
            ),
            ("bv overflow", _receipt("service.ts.v.md", raw, "verifiedmark-ts/0.2", overflow="bv")),
            (
                "widened caps",
                _receipt("service.ts.v.md", raw, "verifiedmark-ts/0.2", capabilities=["io"]),
            ),
            (
                "empty checked_inputs",
                _receipt("service.ts.v.md", raw, "verifiedmark-ts/0.2", checked_inputs={}),
            ),
        ]
        # Also verify legacy v0.2 receipt without evidence[] fails closed.
        legacy = _receipt("service.ts.v.md", raw, "verifiedmark-ts/0.1")
        legacy["schema_version"] = "verifiedmark-report/0.2"
        del legacy["evidence"]
        bad_receipts.append(("legacy v0.2", legacy))

        for label, receipt in bad_receipts:
            with self.subTest(case=label):
                bundle = self.write(
                    "receipts.json", json.dumps([{"spec": "service.ts.v.md", "report": receipt}])
                )
                [issue] = self.check(consumer, attestations=bundle)["diagnostics"]
                self.assertEqual(issue["stage"], "dependencies")

    def test_foreign_attenuation_overflow_and_sidecar_fallback(self):
        foreign_io = self.write(
            "logger.ts.v.md",
            "# ts/logger\n\n"
            "## Permissions\n- Only: `io`\n\n"
            "## Behavior\n\n"
            "### `emit(n: i64) -> i64`\n"
            "- Given `0 <= n <= 10`\n"
            "- Returns `result == n`\n",
        )
        self.write(
            "logger.ts.v.md.verified.json",
            json.dumps(
                _receipt(
                    "logger.ts.v.md",
                    foreign_io.read_bytes(),
                    "verifiedmark-ts/0.2",
                    capabilities=["io"],
                )
            ),
        )
        empty_bundle = self.write("empty.json", "[]")
        self.write(
            "caller.py",
            "import logger\n\n\ndef run_log(n: int) -> int:\n    return logger.emit(n)\n",
        )

        # Pure consumer cannot import an io foreign module.
        pure_spec = self.write(
            "caller.py.v.md",
            "# py/caller\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `logger` from `logger.ts.v.md` (allow: `pure`)\n\n"
            "## Behavior\n\n"
            "### `run_log(n: int) -> int`\n"
            "- Given `0 <= n <= 10`\n"
            "- Returns `result == n`\n",
        )
        [issue] = self.check(pure_spec, attestations=empty_bundle)["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("capability attenuation", issue["message"])

        # Checked consumer cannot import an unbounded foreign module.
        checked_spec = self.write(
            "caller.py.v.md",
            "# py/caller\n\n"
            "## Permissions\n- Only: `io`\n\n"
            "## Limits\n- Overflow: `checked`\n\n"
            "## Imports\n- `logger` from `logger.ts.v.md` (allow: `io`)\n\n"
            "## Behavior\n\n"
            "### `run_log(n: int) -> int`\n"
            "- Given `0 <= n <= 10`\n"
            "- Returns `result == n`\n",
        )
        [issue] = self.check(checked_spec, attestations=empty_bundle)["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("overflow ceiling", issue["message"])

        # Compatible consumer uses sidecar fallback when bundle omits the spec.
        compatible_spec = self.write(
            "caller.py.v.md",
            "# py/caller\n\n"
            "## Permissions\n- Only: `io`\n\n"
            "## Imports\n- `logger` from `logger.ts.v.md` (allow: `io`)\n\n"
            "## Behavior\n\n"
            "### `run_log(n: int) -> int`\n"
            "- Given `0 <= n <= 10`\n"
            "- Returns `result == n`\n",
        )
        self.assertTrue(self.check(compatible_spec, attestations=empty_bundle)["passed"])

    def test_executing_proof_only_foreign_call_in_example_fails_closed(self):
        foreign = self.write(
            "math.go.v.md",
            "# go/math\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `inc(n: i64) -> i64`\n"
            "- Given `0 <= n <= 10`\n"
            "- Returns `result == n + 1`\n",
        )
        self.write(
            "math.go.v.md.verified.json",
            json.dumps(_receipt("math.go.v.md", foreign.read_bytes(), "verifiedmark-go/0.2")),
        )
        spec = self.write(
            "exec_consumer.py.v.md",
            "# py/exec_consumer\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `math` from `math.go.v.md` (allow: `pure`)\n\n"
            "## Behavior\n\n"
            "### `call(n: int) -> int`\n"
            "- Given `0 <= n <= 10`\n"
            "- Returns `result == n + 1`\n\n"
            "| n | returns |\n"
            "| --- | --- |\n"
            "| 1 | 2 |\n",
        )
        self.write(
            "exec_consumer.py",
            "import math\n\n\ndef call(n: int) -> int:\n    return math.inc(n)\n",
        )
        [issue] = self.check(spec)["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertIn("ValueError", issue["message"])
