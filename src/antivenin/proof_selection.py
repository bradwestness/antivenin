"""Run an SMT-only check for a selected set of exports."""

from dataclasses import replace
from typing import TYPE_CHECKING

from verifiedmark import Diagnostic

from .execution import verify_module
from .solver import SolverInput

if TYPE_CHECKING:
    from .verification import Counters, Scan


def prove_selected(
    scan: "Scan", z3: SolverInput, counters: "Counters", names: tuple[str, ...]
) -> None:
    if scan.diagnostics:
        return
    if len(scan.checked) != 1:
        scan.diagnostics.append(
            Diagnostic("export", "Select exports from one behavior specification.")
        )
        return

    [module] = scan.checked
    missing = set(names) - module.exports.keys()
    if missing:
        scan.diagnostics.append(
            Diagnostic(
                "export",
                "Unknown exported functions: " + ", ".join(sorted(missing)),
                spec=str(module.path),
            )
        )
        return

    if not module.exports:
        scan.diagnostics.append(
            Diagnostic(
                "export",
                "Expected a behavior specification with exported functions.",
                spec=str(module.path),
            )
        )
        return
    if not module.proofs or set(names) - module.proofs.keys():
        scan.diagnostics.append(
            Diagnostic(
                "export", "Select an export with an SMT proof obligation.", spec=str(module.path)
            )
        )
        return
    if names:
        proofs = {
            name: proof
            for name, proof in module.proofs.items()
            if name.split(" refines ", 1)[0] in names
            or name.split(" refines ", 1)[0] not in module.exports
        }
        module = replace(module, proofs=proofs)
    counters.proofs, diagnostic = verify_module(module, z3)
    if diagnostic is not None:
        scan.diagnostics.append(diagnostic)
