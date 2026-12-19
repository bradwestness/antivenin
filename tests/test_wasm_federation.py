"""Tests for pure-Python WebAssembly 1.0 execution and executable .wasm federation."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from blake3 import blake3
from verifiedmark import validate_report

from antivenin.cli import main
from antivenin.verification import run
from antivenin.wasm_binary import I32, I64, WasmDecodeError, decode_wasm
from antivenin.wasm_runtime import WasmTrap, WasmVM

Z3 = shutil.which("z3")


def _uleb(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _sleb(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        done = (value == 0 and not (byte & 0x40)) or (value == -1 and (byte & 0x40))
        if done:
            out.append(byte)
            return bytes(out)
        out.append(byte | 0x80)


def _section(section_id: int, payload: bytes) -> bytes:
    return bytes([section_id]) + _uleb(len(payload)) + payload


def _vec(items: list[bytes]) -> bytes:
    return _uleb(len(items)) + b"".join(items)


def _func_type(params: list[int], results: list[int]) -> bytes:
    return b"\x60" + _uleb(len(params)) + bytes(params) + _uleb(len(results)) + bytes(results)


def _func_body(body: bytes, locals_spec: list[tuple[int, int]] | None = None) -> bytes:
    locals_bytes = _vec([_uleb(count) + bytes([kind]) for count, kind in (locals_spec or [])])
    payload = locals_bytes + body + b"\x0b"
    return _uleb(len(payload)) + payload


def _wasm_module(
    types: list[tuple[list[int], list[int]]],
    funcs: list[tuple[int, bytes, list[tuple[int, int]] | None]],
    exports: list[tuple[str, int]],
    *,
    extra_sections: list[bytes] = (),
) -> bytes:
    parts = [b"\x00asm\x01\x00\x00\x00"]
    parts.append(_section(1, _vec([_func_type(p, r) for p, r in types])))
    parts.extend(extra_sections)
    parts.append(_section(3, _vec([_uleb(t_idx) for t_idx, _, _ in funcs])))
    parts.append(
        _section(
            7,
            _vec(
                [
                    _uleb(len(name.encode())) + name.encode() + b"\x00" + _uleb(idx)
                    for name, idx in exports
                ]
            ),
        )
    )
    parts.append(_section(10, _vec([_func_body(body, loc) for _, body, loc in funcs])))
    return b"".join(parts)


def _inc_i64_wasm(delta: int = 1) -> bytes:
    # (func (export "inc") (param i64) (result i64) (i64.add (local.get 0) (i64.const delta)))
    body = b"\x20\x00\x42" + _sleb(delta) + b"\x7c"
    return _wasm_module([([I64], [I64])], [(0, body, None)], [("inc", 0)])


def _wasm_receipt(
    spec_key: str,
    spec_raw: bytes,
    wasm_key: str | None = None,
    wasm_raw: bytes | None = None,
    *,
    algorithm: str = "sha256",
    tool_name: str = "terrane",
    overflow: str = "checked",
    abi: str = "wasm-core-v1",
    eligible: bool = True,
    checked_inputs: dict[str, bytes] | None = None,
) -> dict:
    def _hash(raw: bytes) -> str:
        if algorithm == "blake3":
            return f"blake3:{blake3(raw).hexdigest()}"
        return f"sha256:{hashlib.sha256(raw).hexdigest()}"

    spec_digest = _hash(spec_raw)
    inputs = (
        {k: _hash(v) for k, v in checked_inputs.items()}
        if checked_inputs is not None
        else {spec_key: spec_digest}
    )
    evidence_entry: dict[str, object] = {
        "spec": spec_key,
        "spec_digest": spec_digest,
        "core": "verifiedmark-core/0.3",
        "profile": "verifiedmark-wasm/0.3",
        "effective_policy": {
            "permissions": {"mode": "only", "capabilities": ["pure"]},
            "overflow": overflow,
        },
        "checked_inputs": inputs,
        "eligible": eligible,
    }
    if wasm_key is not None and wasm_raw is not None:
        evidence_entry["artifact"] = {
            "path": wasm_key,
            "digest": _hash(wasm_raw),
            "abi": abi,
        }
    return {
        "schema_version": "verifiedmark-report/0.3",
        "profile": "verifiedmark-wasm/0.3",
        "tool": {"name": tool_name, "version": "0.3.0"},
        "passed": True,
        "stage": "ok",
        "message": "Verified 1 spec(s).",
        "summary": {
            "specs_checked": 1,
            "proofs_proved": 1,
            "proofs_cached": 0,
            "examples_checked": 1,
            "state_machines_verified": 0,
            "fuzz_runs": 0,
            "simulations_run": 0,
        },
        "diagnostics": [],
        "digests": {spec_key: spec_digest},
        "evidence": [evidence_entry],
    }


class WasmRuntimeUnitTests(unittest.TestCase):
    def test_i64_arithmetic_above_2_to_53_and_extremes(self):
        vm = WasmVM(decode_wasm(_inc_i64_wasm(1)))
        self.assertEqual(vm.call_export("inc", [9007199254740993]), 9007199254740994)
        # Signed negative values and wrapping arithmetic at 64-bit boundary.
        self.assertEqual(vm.call_export("inc", [(1 << 64) - 1]), 0)

        # Verify signed SLEB128 boundary constants (-2**63 and 2**63 - 1).
        min_i64 = -(1 << 63)
        max_i64 = (1 << 63) - 1
        wasm = _wasm_module(
            [([], [I64])],
            [
                (0, b"\x42" + _sleb(min_i64), None),
                (0, b"\x42" + _sleb(max_i64), None),
            ],
            [("min64", 0), ("max64", 1)],
        )
        vm2 = WasmVM(decode_wasm(wasm))
        self.assertEqual(vm2.call_export("min64", []), 1 << 63)
        self.assertEqual(vm2.call_export("max64", []), max_i64)

    def test_i32_signed_division_remainder_and_traps(self):
        # div_s and rem_s truncate toward zero in Wasm 1.0.
        wasm = _wasm_module(
            [([I32, I32], [I32])],
            [
                (0, b"\x20\x00\x20\x01\x6d", None),  # i32.div_s
                (0, b"\x20\x00\x20\x01\x6f", None),  # i32.rem_s
                (0, b"\x20\x00\x20\x01\x75", None),  # i32.shr_s
            ],
            [("div_s", 0), ("rem_s", 1), ("shr_s", 2)],
        )
        vm = WasmVM(decode_wasm(wasm))
        neg7 = (-7) & 0xFFFFFFFF
        self.assertEqual(vm.call_export("div_s", [neg7, 2]), (-3) & 0xFFFFFFFF)
        self.assertEqual(vm.call_export("rem_s", [neg7, 2]), (-1) & 0xFFFFFFFF)
        # INT32_MIN % -1 == 0 (must not trap), whereas INT32_MIN / -1 traps.
        self.assertEqual(vm.call_export("rem_s", [0x80000000, 0xFFFFFFFF]), 0)
        with self.assertRaises(WasmTrap):
            vm.call_export("div_s", [0x80000000, 0xFFFFFFFF])
        with self.assertRaises(WasmTrap):
            vm.call_export("div_s", [10, 0])
        self.assertEqual(vm.call_export("shr_s", [(-8) & 0xFFFFFFFF, 1]), (-4) & 0xFFFFFFFF)

    def test_control_flow_loop_if_select_call_and_step_budget(self):
        # sum_to(n): sum 1..n using block + loop + br_if + local.tee + helper add_pair call
        add_pair = b"\x20\x00\x20\x01\x7c"  # (i64, i64) -> i64
        # locals: 0=n (i64), 1=acc (i64)
        # block (void)
        #   loop (void)
        #     local.get 0; i64.const 0; i64.le_s; br_if 1
        #     local.get 1; local.get 0; call 0; local.set 1
        #     local.get 0; i64.const 1; i64.sub; local.set 0
        #     br 0
        #   end
        # end
        # local.get 1
        sum_body = (
            b"\x02\x40"
            b"\x03\x40"
            b"\x20\x00\x42\x00\x57\x0d\x01"
            b"\x20\x01\x20\x00\x10\x00\x21\x01"
            b"\x20\x00\x42\x01\x7d\x21\x00"
            b"\x0c\x00"
            b"\x0b"
            b"\x0b"
            b"\x20\x01"
        )
        # choose(flag: i32, a: i64, b: i64) -> i64 using if/else + select
        choose_body = (
            b"\x20\x00\x04\x7e"
            b"\x20\x01\x20\x02\x20\x00\x1b"  # select(a, b, flag)
            b"\x05"
            b"\x20\x02\x0f"  # return b
            b"\x0b"
        )
        # spin() -> () infinite loop testing step budget
        spin_body = b"\x03\x40\x0c\x00\x0b"
        wasm = _wasm_module(
            [
                ([I64, I64], [I64]),
                ([I64], [I64]),
                ([I32, I64, I64], [I64]),
                ([], []),
            ],
            [
                (0, add_pair, None),
                (1, sum_body, [(1, I64)]),
                (2, choose_body, None),
                (3, spin_body, None),
            ],
            [("sum_to", 1), ("choose", 2), ("spin", 3)],
        )
        vm = WasmVM(decode_wasm(wasm), step_budget=500)
        self.assertEqual(vm.call_export("sum_to", [10]), 55)
        self.assertEqual(vm.call_export("choose", [1, 100, 200]), 100)
        self.assertEqual(vm.call_export("choose", [0, 100, 200]), 200)
        with self.assertRaises(WasmTrap):
            vm.call_export("spin", [])

    def test_rejects_imports_and_malformed_binaries(self):
        # Module with an import section containing 1 imported function
        import_entry = b"\x03env\x01f\x00\x00"
        with_import = _wasm_module(
            [([], [])],
            [],
            [],
            extra_sections=[_section(2, _vec([import_entry]))],
        )
        with self.assertRaises(WasmDecodeError):
            decode_wasm(with_import)
        with self.assertRaises(WasmDecodeError):
            decode_wasm(b"not-wasm")


@unittest.skipUnless(Z3, "Z3 is required for executable Wasm federation proofs")
class WasmFederationTests(unittest.TestCase):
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

    def write_bytes(self, name: str, content: bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def check(self, spec: Path, *, attestations: Path | None = None) -> dict:
        report = run([spec], proof=True, z3=Z3, attestations=attestations)
        self.assertEqual(validate_report(report), [])
        return report

    def test_native_trn_contract_executes_above_2_to_53_across_all_stages(self):
        # Exact contract shape from verifiedmark/conformance/execution/wasm-to-typescript/native.trn.v.md
        native_spec = self.write(
            "native.trn.v.md",
            "# native\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Limits\n- Overflow: checked\n\n"
            "## Behavior\n\n"
            "### `inc(value: i64) -> i64`\n"
            "- Given `value < 9223372036854775807`\n"
            "- Returns `result == value + 1`\n\n"
            "| value | returns |\n"
            "| --- | --- |\n"
            "| 9007199254740993 | 9007199254740994 |\n",
        )
        wasm_bytes = _inc_i64_wasm(1)
        self.write_bytes("native.wasm", wasm_bytes)
        consumer_spec = self.write(
            "receiver.py.v.md",
            "# receiver\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Limits\n- Overflow: `checked`\n\n"
            "## Imports\n- `native.trn.v.md`\n\n"
            "## Behavior\n\n"
            "### `next_value(value: int) -> int`\n"
            "- Given `-9223372036854775808 <= value < 9223372036854775807`\n"
            "- Returns `result == value + 1`\n\n"
            "| value | returns |\n"
            "| --- | --- |\n"
            "| 9007199254740993 | 9007199254740994 |\n\n"
            "#### Scenario: large i64 roundtrip\n"
            "- When `next_value(9007199254740993)`\n"
            "- Then `returns == 9007199254740994`\n\n"
            "#### Fuzz (10 runs, `value`: int(9007199254740990..=9007199254741010))\n"
            "- `result == value + 1`\n\n"
            "#### Simulate (3 seeds, seed_start: 0)\n"
            "- `next_value(9007199254740993) == 9007199254740994`\n\n"
            "## Sequence: Direct and bridged Wasm call\n"
            "```mermaid\n"
            "sequenceDiagram\n"
            "  participant Client\n"
            "  participant Py as receiver\n"
            "  participant Wasm as native\n"
            "  Client->>Py: next_value(9007199254740993)\n"
            "  Py-->>Client: 9007199254740994\n"
            "  Client->>Wasm: inc(9007199254740993)\n"
            "  Wasm-->>Client: 9007199254740994\n"
            "```\n",
        )
        self.write(
            "receiver.py",
            "import native\n\n\ndef next_value(value: int) -> int:\n    return native.inc(value)\n",
        )

        for algorithm in ("sha256", "blake3"):
            with self.subTest(algorithm=algorithm):
                receipt = _wasm_receipt(
                    "native.trn.v.md",
                    native_spec.read_bytes(),
                    "native.wasm",
                    wasm_bytes,
                    algorithm=algorithm,
                )
                bundle = self.write(
                    "receipts.json",
                    json.dumps([{"spec": "native.trn.v.md", "report": receipt}]),
                )
                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    code = main(
                        ["verify", "--json", "--attestations", str(bundle), str(consumer_spec)]
                    )
                self.assertEqual(code, 0, buffer.getvalue())
                report = json.loads(buffer.getvalue())
                self.assertEqual(validate_report(report), [])
                self.assertTrue(report["passed"], report)
                self.assertEqual(report["summary"]["proofs_proved"], 1)
                self.assertEqual(report["summary"]["examples_checked"], 1)
                self.assertEqual(report["summary"]["fuzz_runs"], 10)
                self.assertEqual(report["summary"]["simulations_run"], 3)
                self.assertEqual(report["extensions"]["scenarios_checked"], 1)
                self.assertEqual(report["extensions"]["sequences_checked"], 1)

    def test_wasm_federation_rejects_missing_mutated_and_substituted_artifacts(self):
        native_spec = self.write(
            "native.wasm.v.md",
            "# native\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Limits\n- Overflow: checked\n\n"
            "## Behavior\n\n"
            "### `inc(value: i64) -> i64`\n"
            "- Given `value < 9223372036854775807`\n"
            "- Returns `result == value + 1`\n",
        )
        good_wasm = _inc_i64_wasm(1)
        wasm_file = self.write_bytes("native.wasm", good_wasm)
        consumer_spec = self.write(
            "receiver.py.v.md",
            "# receiver\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Limits\n- Overflow: `checked`\n\n"
            "## Imports\n- `native.wasm.v.md`\n\n"
            "## Behavior\n\n"
            "### `next_value(value: int) -> int`\n"
            "- Given `-9223372036854775808 <= value < 9223372036854775807`\n"
            "- Returns `result == value + 1`\n\n"
            "| value | returns |\n"
            "| --- | --- |\n"
            "| 9007199254740993 | 9007199254740994 |\n",
        )
        self.write(
            "receiver.py",
            "import native\n\n\ndef next_value(value: int) -> int:\n    return native.inc(value)\n",
        )
        receipt = _wasm_receipt(
            "native.wasm.v.md", native_spec.read_bytes(), "native.wasm", good_wasm
        )
        bundle = self.write(
            "receipts.json", json.dumps([{"spec": "native.wasm.v.md", "report": receipt}])
        )

        # Baseline passes.
        self.assertTrue(self.check(consumer_spec, attestations=bundle)["passed"])

        # 1. Missing receipt fails closed at dependencies.
        missing_receipt = self.check(consumer_spec)
        self.assertEqual(missing_receipt["stage"], "dependencies")

        # 2. Receipt without artifact_digests fails closed when sibling .wasm exists.
        no_art_receipt = _wasm_receipt("native.wasm.v.md", native_spec.read_bytes())
        no_art_bundle = self.write(
            "no-art.json", json.dumps([{"spec": "native.wasm.v.md", "report": no_art_receipt}])
        )
        no_art = self.check(consumer_spec, attestations=no_art_bundle)
        self.assertEqual(no_art["stage"], "dependencies")
        self.assertIn("artifact digest", no_art["diagnostics"][0]["message"])

        # 3. Substituted .wasm bytes fail closed at dependencies.
        wasm_file.write_bytes(_inc_i64_wasm(2))
        substituted = self.check(consumer_spec, attestations=bundle)
        self.assertEqual(substituted["stage"], "dependencies")
        self.assertIn("digest differs", substituted["diagnostics"][0]["message"])

        # 4. Missing .wasm artifact when attested fails closed at dependencies.
        wasm_file.unlink()
        missing_wasm = self.check(consumer_spec, attestations=bundle)
        self.assertEqual(missing_wasm["stage"], "dependencies")
        self.assertIn("Missing or unsafe Wasm artifact", missing_wasm["diagnostics"][0]["message"])

        # 5. Symlinked .wasm escaping workspace fails closed at dependencies.
        outside = tempfile.NamedTemporaryFile(delete=False)
        self.addCleanup(lambda: os.unlink(outside.name))
        outside.write(good_wasm)
        outside.close()
        wasm_file.symlink_to(outside.name)
        escaped = self.check(consumer_spec, attestations=bundle)
        self.assertEqual(escaped["stage"], "dependencies")
        wasm_file.unlink()

        # 6. Restore good wasm, reject bad ABI, ineligible, policy mismatch, and mutated spec.
        wasm_file.write_bytes(good_wasm)
        bad_abi = _wasm_receipt(
            "native.wasm.v.md",
            native_spec.read_bytes(),
            "native.wasm",
            good_wasm,
            abi="unknown-abi",
        )
        bad_abi_bundle = self.write(
            "bad-abi.json", json.dumps([{"spec": "native.wasm.v.md", "report": bad_abi}])
        )
        abi_err = self.check(consumer_spec, attestations=bad_abi_bundle)
        self.assertEqual(abi_err["stage"], "dependencies")
        self.assertIn("ABI", abi_err["diagnostics"][0]["message"])

        inelig = _wasm_receipt(
            "native.wasm.v.md", native_spec.read_bytes(), "native.wasm", good_wasm, eligible=False
        )
        inelig_bundle = self.write(
            "inelig.json", json.dumps([{"spec": "native.wasm.v.md", "report": inelig}])
        )
        self.assertEqual(
            self.check(consumer_spec, attestations=inelig_bundle)["stage"], "dependencies"
        )

        bad_pol = _wasm_receipt(
            "native.wasm.v.md",
            native_spec.read_bytes(),
            "native.wasm",
            good_wasm,
            overflow="unbounded",
        )
        bad_pol_bundle = self.write(
            "bad-pol.json", json.dumps([{"spec": "native.wasm.v.md", "report": bad_pol}])
        )
        self.assertEqual(
            self.check(consumer_spec, attestations=bad_pol_bundle)["stage"], "dependencies"
        )

        native_spec.write_text(native_spec.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        mutated_spec = self.check(consumer_spec, attestations=bundle)
        self.assertEqual(mutated_spec["stage"], "dependencies")
        self.assertIn("digest differs", mutated_spec["diagnostics"][0]["message"])

    def test_wasm_signature_mismatch_rejected_at_dependencies(self):
        native_spec = self.write(
            "bad.wasm.v.md",
            "# bad\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `inc(value: i64) -> i64`\n"
            "- Given `0 <= value <= 10`\n"
            "- Returns `result == value + 1`\n",
        )
        # Export inc with i32 instead of i64.
        wrong_sig_wasm = _wasm_module(
            [([I32], [I32])],
            [(0, b"\x20\x00\x41\x01\x6a", None)],
            [("inc", 0)],
        )
        self.write_bytes("bad.wasm", wrong_sig_wasm)
        self.write(
            "bad.wasm.v.md.verified.json",
            json.dumps(
                _wasm_receipt(
                    "bad.wasm.v.md",
                    native_spec.read_bytes(),
                    "bad.wasm",
                    wrong_sig_wasm,
                    overflow="unbounded",
                )
            ),
        )
        consumer = self.write(
            "caller.py.v.md",
            "# caller\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `bad.wasm.v.md`\n\n"
            "## Behavior\n\n"
            "### `call(value: int) -> int`\n"
            "- Given `0 <= value <= 10`\n"
            "- Returns `result == value + 1`\n",
        )
        self.write(
            "caller.py",
            "import bad\n\n\ndef call(value: int) -> int:\n    return bad.inc(value)\n",
        )
        report = self.check(consumer)
        self.assertEqual(report["stage"], "dependencies")
        self.assertIn("signature", report["diagnostics"][0]["message"])
