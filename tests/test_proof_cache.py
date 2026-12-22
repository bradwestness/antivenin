import shutil
from pathlib import Path

import pytest

from antivenin import solver
from antivenin.verification import run

Z3 = shutil.which("z3")
pytestmark = pytest.mark.skipif(Z3 is None, reason="Z3 is required to test proof caching")


def sample(root: Path) -> tuple[Path, Path]:
    spec = root / "answer.py.v.md"
    spec.write_text(
        "# Answer\n\n## Permissions\n\n- Only: `pure`\n\n"
        "## Behavior\n\n### `answer(flag: bool) -> bool`\n\n- Returns `result == flag`\n",
        encoding="utf-8",
    )
    source = root / "answer.py"
    source.write_text("def answer(flag: bool) -> bool:\n    return flag\n", encoding="utf-8")
    return spec, source


def test_cache_reuses_only_valid_proof_receipts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    spec, source = sample(tmp_path)
    cache = tmp_path / "private-cache"
    z3 = solver.Solver(Z3).with_cache(cache)
    calls = []
    original = solver.query

    def record(executable, script):
        calls.append(script)
        return original(executable, script)

    monkeypatch.setattr(solver, "query", record)
    first = run([spec], proof=True, z3=z3)
    assert first["passed"]
    fresh = len(calls)
    calls.clear()

    assert run([spec], proof=True, z3=z3) == first
    assert 0 < len(calls) < fresh
    calls.clear()

    entries = list(cache.glob("*.unsat"))
    assert entries
    for entry in entries:
        entry.write_bytes(b"invalid")
    assert run([spec], proof=True, z3=z3) == first
    assert len(calls) == fresh
    calls.clear()

    source.write_text(
        source.read_text(encoding="utf-8") + "# Changed snapshot.\n", encoding="utf-8"
    )
    updated = run([spec], proof=True, z3=z3)
    assert updated["evidence"][0]["checked_inputs"] != first["evidence"][0]["checked_inputs"]
    assert {k: v for k, v in updated.items() if k != "evidence"} == {
        k: v for k, v in first.items() if k != "evidence"
    }
    assert len(calls) == fresh


def test_cache_does_not_store_refutations(tmp_path: Path):
    spec, source = sample(tmp_path)
    cache = tmp_path / "private-cache"
    z3 = solver.Solver(Z3).with_cache(cache)
    assert run([spec], proof=True, z3=z3)["passed"]
    entries = set(cache.glob("*.unsat"))

    source.write_text("def answer(flag: bool) -> bool:\n    return not flag\n", encoding="utf-8")
    report = run([spec], proof=True, z3=z3)
    assert report["stage"] == "proof"
    assert "witness" in report["diagnostics"][0]
    assert run([spec], proof=True, z3=z3) == report
    assert set(cache.glob("*.unsat")) == entries


def test_linked_spec_bytes_are_part_of_the_snapshot(tmp_path: Path):
    example = Path(__file__).resolve().parents[1] / "examples/warehouse"
    for filename in ("stock.py", "stock.py.v.md", "lifecycle.py", "lifecycle.py.v.md"):
        shutil.copyfile(example / filename, tmp_path / filename)
    cache = tmp_path / "private-cache"
    z3 = solver.Solver(Z3).with_cache(cache)
    lifecycle = tmp_path / "lifecycle.py.v.md"
    stock = tmp_path / "stock.py.v.md"

    first = run([lifecycle], proof=True, z3=z3)
    assert first["passed"]
    saved = set(cache.glob("*.unsat"))
    assert saved
    stock.write_text(stock.read_text(encoding="utf-8") + "\n<!-- Snapshot change. -->\n")
    updated = run([lifecycle], proof=True, z3=z3)
    assert updated["evidence"][0]["checked_inputs"] != first["evidence"][0]["checked_inputs"]
    assert {k: v for k, v in updated.items() if k != "evidence"} == {
        k: v for k, v in first.items() if k != "evidence"
    }
    assert set(cache.glob("*.unsat")) > saved


def test_unusable_cache_configuration_leaves_verification_available(tmp_path: Path):
    spec, _ = sample(tmp_path)
    loop = tmp_path / "cache-loop"
    loop.symlink_to(loop)
    z3 = solver.Solver(Z3).with_cache(loop)
    assert z3.cache is None
    assert run([spec], proof=True, z3=z3)["passed"]
