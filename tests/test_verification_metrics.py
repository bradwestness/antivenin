import io
import json
import shutil
from contextlib import redirect_stdout
from pathlib import Path

import pytest
from verifiedmark import validate_report

from antivenin.cli import main
from antivenin.metrics import Metrics, completeness_percent
from antivenin.verification import run

Z3 = shutil.which("z3")
pytestmark = pytest.mark.skipif(Z3 is None, reason="Z3 is required for measured verification")


def pair(root: Path, code: str, behavior: str) -> Path:
    spec = root / "decision.py.v.md"
    spec.write_text(
        "# Decision\n\n## Permissions\n\n- Only: `pure`\n\n## Behavior\n\n" + behavior,
        encoding="utf-8",
    )
    (root / "decision.py").write_text(code, encoding="utf-8")
    return spec


def test_metrics_cover_only_executed_branches_and_filter_equivalent_mutants(tmp_path: Path):
    spec = pair(
        tmp_path,
        "def decide(flag: bool, units: int) -> int:\n"
        "    if flag:\n        return units + 1\n    return units + 0\n",
        "### `decide(flag: bool, units: int) -> int`\n\n"
        "- When `flag`, returns `result == units + 1`\n"
        "- When `not flag`, returns `result == units`\n\n"
        "| flag | units | returns |\n| --- | --- | --- |\n| true | 1 | 2 |\n",
    )
    report = run([spec], proof=True, z3=Z3, metrics=Metrics(coverage=True, mutation=True))
    assert report["passed"], report["diagnostics"]
    assert validate_report(report) == []
    assert report["summary"]["branch_coverage"] == {"count": 1, "total": 2}
    assert report["summary"]["mutation_completeness"] == {"count": 1, "total": 1}
    mutants = report["extensions"]["measurements"]["mutants"]
    assert mutants["killed"] == 1
    assert mutants["equivalent"] == 1
    assert mutants["survived"] == mutants["skipped"] == 0
    assert run([spec], proof=True, z3=Z3, metrics=Metrics(coverage=True, mutation=True)) == report


@pytest.mark.parametrize("add_example", [False, True])
def test_examples_can_kill_a_mutant_that_satisfies_the_contract(tmp_path: Path, add_example: bool):
    behavior = "### `decide(units: int) -> int`\n\n- Given `units >= 1`\n- Returns `result >= 0`\n"
    if add_example:
        behavior += "\n| units | returns |\n| --- | --- |\n| 1 | 2 |\n"
    spec = pair(tmp_path, "def decide(units: int) -> int:\n    return units + 1\n", behavior)

    ordinary = run([spec], proof=True, z3=Z3)
    assert "mutation_completeness" not in ordinary["summary"]
    report = run([spec], proof=True, z3=Z3, metrics=Metrics(mutation=True))
    assert report["passed"], report["diagnostics"]
    assert report["summary"]["mutation_completeness"] == {"count": int(add_example), "total": 1}
    mutants = report["extensions"]["measurements"]["mutants"]
    assert mutants["killed"] == int(add_example)
    assert mutants["survived"] == int(not add_example)


def test_coverage_unifies_root_and_dependency_code_objects(tmp_path: Path):
    base = tmp_path / "base.py"
    base.write_text(
        "def decide(flag: bool) -> int:\n    if flag:\n        return 1\n    return 0\n"
    )
    base.with_suffix(".py.v.md").write_text(
        "# Base\n\n## Permissions\n\n- Only: `pure`\n\n"
        "## Behavior\n\n### `decide(flag: bool) -> int`\n\n"
        "- When `flag`, returns `result == 1`\n- When `not flag`, returns `result == 0`\n",
        encoding="utf-8",
    )
    caller = tmp_path / "caller.py"
    caller.write_text(
        "from . import base\n\ndef decide(flag: bool) -> int:\n    return base.decide(flag)\n"
    )
    caller.with_suffix(".py.v.md").write_text(
        "# Caller\n\n## Permissions\n\n- Only: `pure`\n\n"
        "## Imports\n\n- `base` from `base.py.v.md`\n\n"
        "## Behavior\n\n### `decide(flag: bool) -> int`\n\n"
        "- Returns `0 <= result <= 1`\n\n"
        "| flag | returns |\n| --- | --- |\n| true | 1 |\n| false | 0 |\n",
        encoding="utf-8",
    )
    report = run([tmp_path], proof=True, z3=Z3, metrics=Metrics(coverage=True))
    assert report["passed"], report["diagnostics"]
    assert report["summary"]["branch_coverage"] == {"count": 2, "total": 2}


@pytest.mark.parametrize(
    ("code", "behavior"),
    [
        (
            "def decide(units: int) -> int:\n    return units + units\n",
            "### `decide(units: int) -> int`\n\n"
            "- Given `units == 0`\n- Returns `result == 0`\n\n"
            "| units | returns |\n| --- | --- |\n| 1 | 2 |\n",
        ),
        (
            "def decide(raw: bytes, index: int) -> int:\n    return raw[index + 1]\n",
            "### `decide(raw: bytes, index: int) -> int`\n\n"
            "- Given `len(raw) == 3 and index == 1`\n- Returns `0 <= result <= 255`\n\n"
            '| raw | index | returns |\n| --- | --- | --- |\n| b"abc" | -3 | 98 |\n',
        ),
    ],
    ids=["equivalence-on-given", "runtime-index-error"],
)
def test_declared_cases_can_kill_mutants_outside_the_proof_domain(
    tmp_path: Path, code: str, behavior: str
):
    spec = pair(tmp_path, code, behavior)
    report = run([spec], proof=True, z3=Z3, metrics=Metrics(mutation=True))
    assert report["passed"], report["diagnostics"]
    assert report["summary"]["mutation_completeness"] == {"count": 1, "total": 1}


def test_mutation_equivalence_distinguishes_signed_zero(tmp_path: Path):
    spec = pair(
        tmp_path,
        "def decide() -> float:\n    return -0.0 + 0.0\n",
        "### `decide() -> float`\n\n- Returns `result == 0.0`\n",
    )
    report = run([spec], proof=True, z3=Z3, metrics=Metrics(mutation=True))
    assert report["passed"], report["diagnostics"]
    assert report["summary"]["mutation_completeness"] == {"count": 0, "total": 1}


def test_min_coverage_gate_enforces_oracle_floor_threshold_and_short_circuits(tmp_path: Path):
    assert completeness_percent(0, 0) == 100
    assert completeness_percent(1, 2) == 50
    assert completeness_percent(2, 3) == 66

    spec = pair(
        tmp_path,
        "def decide(flag: bool, units: int) -> int:\n"
        "    if flag:\n        return units + 1\n    return units + 0\n",
        "### `decide(flag: bool, units: int) -> int`\n\n"
        "- When `flag`, returns `result == units + 1`\n"
        "- When `not flag`, returns `result == units`\n\n"
        "| flag | units | returns |\n| --- | --- | --- |\n| true | 1 | 2 |\n",
    )

    # 1/2 branches = 50%: passes --min-coverage 50.
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(["verify", "--json", "--min-coverage", "50", str(spec)])
    assert code == 0
    ok_report = json.loads(buf.getvalue())
    assert validate_report(ok_report) == []
    assert ok_report["passed"] is True
    assert ok_report["summary"]["branch_coverage"] == {"count": 1, "total": 2}

    # 50% < 51%: fails at stage "coverage" and short-circuits before mutation.
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(
            ["verify", "--json", "--min-coverage", "51", "--min-mutation", "100", str(spec)]
        )
    assert code == 1
    fail_report = json.loads(buf.getvalue())
    assert validate_report(fail_report) == []
    assert fail_report["passed"] is False
    assert fail_report["stage"] == "coverage"
    assert fail_report["summary"]["branch_coverage"] == {"count": 1, "total": 2}
    assert "mutation_completeness" not in fail_report["summary"]
    [issue] = fail_report["diagnostics"]
    assert issue["stage"] == "coverage"
    assert issue["witness"]["kind"] == "coverage"
    assert issue["witness"]["expected"] == 51
    assert issue["witness"]["actual"] == 50


def test_branchless_function_has_100_percent_coverage(tmp_path: Path):
    spec = pair(
        tmp_path,
        "def inc(n: int) -> int:\n    return n + 1\n",
        "### `inc(n: int) -> int`\n\n- Returns `result == n + 1`\n",
    )
    report = run([spec], proof=True, z3=Z3, metrics=Metrics(min_coverage=100))
    assert report["passed"], report["diagnostics"]
    assert validate_report(report) == []
    assert report["summary"]["branch_coverage"] == {"count": 0, "total": 0}


def test_min_mutation_gate_reports_witness_and_counts_outside_given_kills(tmp_path: Path):
    # Surviving mutant when only weak postcondition exists (units + 1 -> units - 1 still >= 0).
    weak = pair(
        tmp_path,
        "def decide(units: int) -> int:\n    return units + 1\n",
        "### `decide(units: int) -> int`\n\n- Given `units >= 1`\n- Returns `result >= 0`\n",
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(["verify", "--json", "--min-mutation", "100", str(weak)])
    assert code == 1
    fail_report = json.loads(buf.getvalue())
    assert validate_report(fail_report) == []
    assert fail_report["passed"] is False
    assert fail_report["stage"] == "mutation"
    assert fail_report["summary"]["mutation_completeness"] == {"count": 0, "total": 1}
    [issue] = fail_report["diagnostics"]
    assert issue["stage"] == "mutation"
    assert issue["target"] == "decide"
    assert issue["witness"]["kind"] == "mutation"
    assert issue["witness"]["expected"] == 100
    assert issue["witness"]["actual"] == 0
    assert "units" in issue["witness"]["inputs"]

    # Concrete case outside Given kills the mutant per SPEC.md §12 and passes --min-mutation 100.
    outside_given = pair(
        tmp_path,
        "def decide(units: int) -> int:\n    return units + units\n",
        "### `decide(units: int) -> int`\n\n"
        "- Given `units == 0`\n- Returns `result == 0`\n\n"
        "| units | returns |\n| --- | --- |\n| 1 | 2 |\n",
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(["verify", "--json", "--min-mutation", "100", str(outside_given)])
    assert code == 0
    ok_report = json.loads(buf.getvalue())
    assert validate_report(ok_report) == []
    assert ok_report["passed"] is True
    assert ok_report["summary"]["mutation_completeness"] == {"count": 1, "total": 1}


def test_cli_rejects_out_of_range_percentage_flags():
    for flag in ("--min-coverage", "--min-mutation"):
        for bad in ("-1", "101"):
            with pytest.raises(SystemExit) as exc:
                main(["verify", flag, bad])
            assert exc.value.code == 2
