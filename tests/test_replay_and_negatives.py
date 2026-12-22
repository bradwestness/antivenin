"""Reproducible virtual-host replay divergence and negative-case tests."""

import shutil
import tempfile
import unittest
from pathlib import Path

from verifiedmark import validate_report

from antivenin.simulation import run_simulation
from antivenin.verification import check_module, run

Z3 = shutil.which("z3")


class ReplayAndNegativeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "pyproject.toml").touch()

    def write(self, name: str, content: str | bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def test_simulation_detects_value_and_host_effect_replay_divergence(self):
        spec = self.write(
            "replay.py.v.md",
            "# hosts/replay\n\n"
            "## Permissions\n- Only: `io, fs`\n\n"
            "## Behavior\n\n"
            "### `ping(x: int, *, fs_write: Callable[[str, bytes], None], "
            "write_stdout: Callable[[bytes], None]) -> int`\n\n"
            "#### Simulate (2 seeds, seed_start: 17)\n"
            "- `ping(1) >= 1`\n",
        )
        self.write(
            "replay.py",
            "from collections.abc import Callable\n\n\n"
            "def ping(\n"
            "    x: int,\n"
            "    *,\n"
            "    fs_write: Callable[[str, bytes], None],\n"
            "    write_stdout: Callable[[bytes], None],\n"
            ") -> int:\n"
            "    fs_write('log.txt', b'ok')\n"
            "    write_stdout(b'ok')\n"
            "    return x\n",
        )
        checked, issues = check_module(spec)
        self.assertEqual(issues, [])
        assert checked is not None
        [plan] = checked.simulations

        # 1. Return value diverges on replay of first seed.
        calls = 0

        def diverging_value(x, *, fs_write, write_stdout):
            nonlocal calls
            calls += 1
            return x + calls

        count, issue = run_simulation(plan, {"ping": diverging_value}, str(spec))
        self.assertEqual(count, 1)
        assert issue is not None
        self.assertEqual(issue.stage, "simulate")
        self.assertIn("replay diverged", issue.message.lower())
        self.assertEqual(issue.witness, {"kind": "simulate", "seed": 17})

        # 2. Return value matches, but virtual host effects diverge on replay.
        effect_calls = 0

        def diverging_host(x, *, fs_write, write_stdout):
            nonlocal effect_calls
            effect_calls += 1
            payload = b"first" if effect_calls == 1 else b"second"
            fs_write("log.txt", payload)
            write_stdout(payload)
            return x

        count, issue = run_simulation(plan, {"ping": diverging_host}, str(spec))
        self.assertEqual(count, 1)
        assert issue is not None
        self.assertEqual(issue.stage, "simulate")
        self.assertIn("replay diverged", issue.message.lower())
        self.assertEqual(issue.witness, {"kind": "simulate", "seed": 17})

    def test_unexpected_http_method_and_mismatched_request_body_fail_scenario(self):
        self.write(
            "client.py",
            "from collections.abc import Callable\n\n\n"
            "def send(\n"
            "    method: str,\n"
            "    payload: bytes,\n"
            "    *,\n"
            "    http_request: Callable[[str, str, bytes], bytes | None],\n"
            ") -> bytes:\n"
            "    reply = http_request(method, 'https://api.test/submit', payload)\n"
            "    return b'none' if reply is None else reply\n",
        )

        # Unexpected HTTP method has no registered response.
        bad_method = self.write(
            "client.py.v.md",
            "# hosts/client\n\n"
            "## Permissions\n- Only: `http`\n\n"
            "## Behavior\n\n"
            "### `send(method: str, payload: bytes, *, "
            "http_request: Callable[[str, str, bytes], bytes | None]) -> bytes`\n\n"
            "#### Scenario: unexpected method\n"
            '- Given `http POST "https://api.test/submit" -> 200 "ok"`\n'
            '- When `send("GET", "body")`\n'
            '- Then `returns == "ok"`\n',
        )
        report = run([bad_method], proof=True, z3=Z3 or "missing")
        self.assertEqual(validate_report(report), [])
        [issue] = report["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertIn("no registered response", issue["message"])

        # Registered method matches, but outbound body differs from expectation.
        bad_body = self.write(
            "client.py.v.md",
            "# hosts/client\n\n"
            "## Permissions\n- Only: `http`\n\n"
            "## Behavior\n\n"
            "### `send(method: str, payload: bytes, *, "
            "http_request: Callable[[str, str, bytes], bytes | None]) -> bytes`\n\n"
            "#### Scenario: mismatched request body\n"
            '- Given `http POST "https://api.test/submit" -> 200 "ok"`\n'
            '- When `send("POST", "actual-body")`\n'
            '- Then `http POST "https://api.test/submit" was called with "expected-body"`\n',
        )
        report = run([bad_body], proof=True, z3=Z3 or "missing")
        self.assertEqual(validate_report(report), [])
        [issue] = report["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertEqual(issue["witness"]["expected"], True)
        self.assertEqual(issue["witness"]["actual"], False)

    def test_file_fixture_byte_and_text_mismatch_reports_concrete_witness(self):
        self.write("fixtures/expected.bin", b"\x01\x02\x03")
        self.write("fixtures/expected.txt", "hello world\n")
        self.write(
            "files.py",
            "def echo_bytes(data: bytes) -> bytes:\n"
            "    return b'\\x01\\x02\\x04'\n\n\n"
            "def echo_text(data: str) -> str:\n"
            "    return 'goodbye world\\n'\n",
        )

        # Bytes mismatch witness from @file(...)
        bytes_spec = self.write(
            "files.py.v.md",
            "# fixtures/files\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `echo_bytes(data: bytes) -> bytes`\n\n"
            "| data | returns |\n"
            "| --- | --- |\n"
            '| @file("fixtures/expected.bin") | @file("fixtures/expected.bin") |\n\n'
            "### `echo_text(data: str) -> str`\n"
            "- Unchecked: `exercised in text fixture`\n",
        )
        report = run([bytes_spec], proof=True, z3=Z3 or "missing")
        self.assertEqual(validate_report(report), [])
        [issue] = report["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertEqual(issue["witness"]["seed"], 0)
        self.assertEqual(issue["witness"]["expected"], [1, 2, 3])
        self.assertEqual(issue["witness"]["actual"], [1, 2, 4])

        # Text mismatch witness from @file(...)
        text_spec = self.write(
            "files.py.v.md",
            "# fixtures/files\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `echo_bytes(data: bytes) -> bytes`\n"
            "- Unchecked: `exercised in bytes fixture`\n\n"
            "### `echo_text(data: str) -> str`\n\n"
            "| data | returns |\n"
            "| --- | --- |\n"
            '| @file("fixtures/expected.txt") | @file("fixtures/expected.txt") |\n',
        )
        report = run([text_spec], proof=True, z3=Z3 or "missing")
        self.assertEqual(validate_report(report), [])
        [issue] = report["diagnostics"]
        self.assertEqual(issue["stage"], "scenario")
        self.assertEqual(issue["witness"]["seed"], 0)
        self.assertEqual(issue["witness"]["expected"], "hello world\n")
        self.assertEqual(issue["witness"]["actual"], "goodbye world\n")

    @unittest.skipUnless(Z3, "Z3 is required for cross-module verification")
    def test_cross_module_unlisted_helper_is_rejected_at_dependencies(self):
        self.write(
            "provider.py.v.md",
            "# mod/provider\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Behavior\n\n"
            "### `public_fn(x: int) -> int`\n"
            "- Returns `result == x + 1`\n",
        )
        self.write(
            "provider.py",
            "def _private_helper(x: int) -> int:\n"
            "    return x + 1\n\n\n"
            "def public_fn(x: int) -> int:\n"
            "    return _private_helper(x)\n",
        )
        consumer = self.write(
            "consumer.py.v.md",
            "# mod/consumer\n\n"
            "## Permissions\n- Only: `pure`\n\n"
            "## Imports\n- `provider` from `provider.py.v.md`\n\n"
            "## Behavior\n\n"
            "### `bypass(x: int) -> int`\n"
            "- Returns `result == x + 1`\n",
        )
        self.write(
            "consumer.py",
            "import provider\n\n\ndef bypass(x: int) -> int:\n"
            "    return provider._private_helper(x)\n",
        )
        report = run([consumer], proof=True, z3=Z3)
        self.assertEqual(validate_report(report), [])
        [issue] = report["diagnostics"]
        self.assertEqual(issue["stage"], "dependencies")
        self.assertIn("Unverified dependency export provider._private_helper", issue["message"])
