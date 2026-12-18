import json
import subprocess
from pathlib import Path

import pytest

from antivenin import solver
from antivenin.cli import main
from antivenin.verification import run

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/refunds/refund_limit.py.v.md"


def test_timeout_names_the_source_obligation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    def z3(args, *, input, timeout, **kwargs):
        assert "(set-option :timeout 17)\n" in input
        assert timeout == pytest.approx(3.017)
        return subprocess.CompletedProcess(args, 0, 'unknown\n(:reason-unknown "timeout")\n', "")

    monkeypatch.setattr(solver.subprocess, "run", z3)
    assert main(["verify", "--timeout-ms", "17", "--json", str(EXAMPLE)]) == 1
    report = json.loads(capsys.readouterr().out)
    [diagnostic] = report["diagnostics"]
    assert diagnostic["stage"] == "proof"
    assert "timeout" in diagnostic["message"]
    assert "Checking" in diagnostic["message"]
    assert diagnostic["target"]
    assert diagnostic["file"]


def test_timeout_names_the_contract_clause(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    spec = tmp_path / "answer.py.v.md"
    spec.write_text(
        "# Answer\n\n## Permissions\n\n- Only: `pure`\n\n"
        "## Behavior\n\n### `answer() -> bool`\n\n- Returns `result == true`\n",
        encoding="utf-8",
    )
    (tmp_path / "answer.py").write_text(
        "def answer() -> bool:\n    return True\n", encoding="utf-8"
    )
    responses = iter(["sat", 'unknown\n(:reason-unknown "timeout")'])

    def z3(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, next(responses), "")

    monkeypatch.setattr(solver.subprocess, "run", z3)
    report = run([spec], proof=True, z3=solver.Solver("z3", 17))
    [diagnostic] = report["diagnostics"]
    assert "Checking: result == true" in diagnostic["message"]
    assert diagnostic["file"] == str(spec)
    assert diagnostic["line"] == 11


def test_unknown_model_replay_still_names_the_refuted_obligation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    spec = tmp_path / "answer.py.v.md"
    spec.write_text(
        "# Answer\n\n## Permissions\n\n- Only: `pure`\n\n"
        "## Behavior\n\n### `answer(sample: int) -> bool`\n\n- Returns `result == true`\n",
        encoding="utf-8",
    )
    (tmp_path / "answer.py").write_text(
        "def answer(sample: int) -> bool:\n    return False\n", encoding="utf-8"
    )
    responses = iter(["sat", "sat", 'unknown\n(error "model is not available")'])

    def z3(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, next(responses), "")

    monkeypatch.setattr(solver.subprocess, "run", z3)
    report = run([spec], proof=True, z3=solver.Solver("z3", 17))
    [diagnostic] = report["diagnostics"]
    assert report["stage"] == "proof"
    assert "Checking: result == true" in diagnostic["message"]
    assert diagnostic["line"] == 11
    assert "witness" not in diagnostic


def test_unknown_cannot_satisfy_an_expected_proof_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    spec = tmp_path / "native.py.v.md"
    spec.write_text(
        "# Native\n\n## Permissions\n\n- Only: `pure`\n\n"
        "## Expect Failure\n\n- Stage: `proof`\n\n"
        "## Tests\n\n### `test_safe() -> bool`\n",
        encoding="utf-8",
    )
    (tmp_path / "native.py").write_text(
        "def test_safe() -> bool:\n    payload = b'x'\n    return payload[0] == 120\n",
        encoding="utf-8",
    )
    responses = iter(["sat", 'unknown\n(:reason-unknown "timeout")'])

    def z3(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, next(responses), "")

    monkeypatch.setattr(solver.subprocess, "run", z3)
    report = run([spec], proof=True, z3=solver.Solver("z3", 17))
    assert not report["passed"]
    assert report["stage"] == "proof"
    assert report["extensions"]["expected_failures"] == 0
