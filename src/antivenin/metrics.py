"""Measure and enforce the optional Core coverage and mutation stages."""

from contextlib import nullcontext
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from verifiedmark import Diagnostic

from .branch_coverage import BranchCoverage
from .execution import run_pipeline
from .mutation import SurvivingMutant, measure_mutation_details
from .solver import SolverInput

if TYPE_CHECKING:
    from .verification import Counters, Scan


@dataclass(frozen=True)
class Metrics:
    coverage: bool = False
    mutation: bool = False
    min_coverage: int | None = None
    min_mutation: int | None = None


def completeness_percent(count: int, total: int) -> int:
    """Compute the canonical ORACLE.md §1.3 #4 integer completeness percentage."""
    return 100 if total == 0 else (count * 100) // total


def _coverage_diagnostic(
    coverage: BranchCoverage, minimum: int, fallback_spec: str | None
) -> Diagnostic | None:
    covered, total = len(coverage.observed), coverage.total
    pct = completeness_percent(covered, total)
    if pct >= minimum:
        return None
    uncovered = coverage.uncovered_spec()
    return Diagnostic(
        stage="coverage",
        message=(
            f"Branch coverage {pct}% ({covered}/{total}) is below required minimum {minimum}%."
        ),
        spec=str(uncovered) if uncovered is not None else fallback_spec,
        witness={
            "kind": "coverage",
            "expected": minimum,
            "actual": pct,
            "covered": covered,
            "total": total,
        },
    )


def _mutation_diagnostic(
    killed: int,
    total: int,
    minimum: int,
    survivors: list[SurvivingMutant],
    fallback_spec: str | None,
) -> Diagnostic | None:
    pct = completeness_percent(killed, total)
    if pct >= minimum:
        return None
    survivor = survivors[0] if survivors else None
    witness: dict[str, object] = {
        "kind": "mutation",
        "expected": minimum,
        "actual": pct,
        "killed": killed,
        "total": total,
    }
    if survivor is not None and survivor.inputs is not None:
        witness["inputs"] = survivor.inputs
    return Diagnostic(
        stage="mutation",
        message=(
            f"Mutation completeness {pct}% ({killed}/{total}) is below required minimum {minimum}%."
        ),
        spec=survivor.spec if survivor is not None else fallback_spec,
        target=survivor.function if survivor is not None else None,
        witness=witness,
    )


def run_measured(scan: "Scan", z3: SolverInput, counters: "Counters", metrics: Metrics) -> dict:
    want_coverage = metrics.coverage or metrics.min_coverage is not None
    want_mutation = metrics.mutation or metrics.min_mutation is not None
    coverage = BranchCoverage(scan.checked) if want_coverage and not scan.diagnostics else None
    with coverage.collecting() if coverage is not None else nullcontext():
        run_pipeline(scan, z3, counters)
    if scan.diagnostics:
        return {}

    summary, measurements = {}, {}
    fallback_spec = str(scan.checked[0].path) if scan.checked else None
    if coverage is not None:
        summary["branch_coverage"] = {"count": len(coverage.observed), "total": coverage.total}
        if metrics.min_coverage is not None and (
            issue := _coverage_diagnostic(coverage, metrics.min_coverage, fallback_spec)
        ):
            scan.diagnostics.append(issue)
            return {"summary": summary, "measurements": measurements}
    if want_mutation:
        mutation, survivors = measure_mutation_details(scan.checked, z3)
        summary["mutation_completeness"] = {"count": mutation.killed, "total": mutation.total}
        measurements["mutants"] = asdict(mutation)
        if metrics.min_mutation is not None and (
            issue := _mutation_diagnostic(
                mutation.killed, mutation.total, metrics.min_mutation, survivors, fallback_spec
            )
        ):
            scan.diagnostics.append(issue)
    return {"summary": summary, "measurements": measurements}
