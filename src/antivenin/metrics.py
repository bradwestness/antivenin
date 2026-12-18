"""Measure the optional Core stages without affecting ordinary verification."""

from contextlib import nullcontext
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from .branch_coverage import BranchCoverage
from .execution import run_pipeline
from .mutation import measure_mutation
from .solver import SolverInput

if TYPE_CHECKING:
    from .verification import Counters, Scan


@dataclass(frozen=True)
class Metrics:
    coverage: bool = False
    mutation: bool = False


def run_measured(scan: "Scan", z3: SolverInput, counters: "Counters", metrics: Metrics) -> dict:
    coverage = BranchCoverage(scan.checked) if metrics.coverage and not scan.diagnostics else None
    with coverage.collecting() if coverage is not None else nullcontext():
        run_pipeline(scan, z3, counters)
    if scan.diagnostics:
        return {}

    summary, measurements = {}, {}
    if coverage is not None:
        summary["branch_coverage"] = {"count": len(coverage.observed), "total": coverage.total}
    if metrics.mutation:
        mutation = measure_mutation(scan.checked, z3)
        summary["mutation_completeness"] = {"count": mutation.killed, "total": mutation.total}
        measurements["mutants"] = asdict(mutation)
    return {"summary": summary, "measurements": measurements}
