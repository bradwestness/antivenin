"""Run the checked proof, scenario, and simulation stages."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from typing import TYPE_CHECKING

from verifiedmark import Diagnostic

from .errors import VerificationError
from .examples import example_value, matches_example, namespace_for
from .fuzz import run_fuzz
from .interaction import run_sequence
from .native import expects_failure, run_native
from .proof import prove
from .proof_cache import snapshot_digest
from .scenarios import run_scenario
from .simulation import run_simulation
from .solver import Solver, SolverInput
from .state_machine import run_machine
from .vacuity import check_vacuity
from .value_types import report_inputs, report_value

if TYPE_CHECKING:
    from .verification import CheckedModule, Counters, Scan


def run_examples(module: CheckedModule) -> tuple[int, Diagnostic | None]:
    if not module.examples:
        return 0, None
    namespace = module_namespace(module)
    for count, example in enumerate(module.examples, 1):
        try:
            actual = example_value(namespace, example)
        except (ArithmeticError, ValueError, TypeError) as error:
            return count, Diagnostic(
                "scenario",
                f"Markdown example raised {type(error).__name__}.",
                spec=str(module.path),
                target=example.function,
                line=example.line,
                witness={
                    "kind": "example",
                    "seed": example.seed,
                    "inputs": report_inputs(example.inputs),
                },
            )
        if not matches_example(actual, example):
            return count, Diagnostic(
                "scenario",
                "Markdown example returned a different value or stdout.",
                spec=str(module.path),
                target=example.function,
                line=example.line,
                witness={
                    "kind": "example",
                    "seed": example.seed,
                    "inputs": report_inputs(example.inputs),
                    "expected": report_value(example.expected),
                    "actual": report_value(actual.value),
                    **(
                        {
                            "stdout": report_value(actual.stdout),
                            "expected_stdout": report_value(example.stdout),
                        }
                        if example.stdout is not None
                        else {}
                    ),
                },
            )
    return len(module.examples), None


def verify_module(module: CheckedModule, z3: SolverInput) -> tuple[int, Diagnostic | None]:
    total = 0
    for dependency in module.linked_modules:
        count, issue = verify_module(dependency, z3)
        total += count
        if issue is not None:
            return total, issue
    if isinstance(z3, Solver) and z3.cache is not None:
        z3 = replace(z3, cache_scope=snapshot_digest(module))
    for count, (name, proof) in enumerate(module.proofs.items()):
        try:
            if diagnostic := prove(proof, z3, str(module.path), name):
                return total + count, diagnostic
        except VerificationError as error:
            return total + count, error.diagnostic(module.path, target=name)
    return total + len(module.proofs), None


class _ForeignValueError(ValueError):
    """Non-modeled error raised when invoking a proof-only foreign import at runtime."""


class ForeignNamespace:
    """Fail-closed runtime stub for proof-only foreign specification imports."""

    def __init__(self, alias: str):
        self._alias = alias

    def __getattr__(self, name: str):
        def _unsupported(*args, **kwargs):
            raise _ForeignValueError(
                f"Foreign export {self._alias}.{name} is proof-only and has no Python execution ABI."
            )

        return _unsupported


def module_namespace(module: CheckedModule, checked: dict | None = None) -> dict:
    if checked is None:
        checked = {}
    if namespace := checked.get(module.path.resolve()):
        return namespace
    imports = {
        alias: (
            SimpleNamespace(**module.foreign_runtimes[alias])
            if alias in module.foreign_runtimes
            else ForeignNamespace(alias)
        )
        for alias in module.foreign_imports
    }
    for alias, child in module.children.items():
        namespace = module_namespace(child, checked)
        imports[alias] = SimpleNamespace(**{name: namespace[name] for name in child.exports})
        imports.update(
            {name: namespace[name] for name, owner in module.type_imports.items() if owner == alias}
        )
    namespace = namespace_for(module.code, imports)
    checked[module.path.resolve()] = namespace
    return namespace


def run_scenarios(module: CheckedModule, z3: SolverInput = "z3") -> tuple[int, Diagnostic | None]:
    if not module.scenarios:
        return 0, None
    namespace = module_namespace(module)
    for count, scenario in enumerate(module.scenarios, 1):
        if diagnostic := run_scenario(namespace, scenario, str(module.path), z3=z3):
            return count, diagnostic
    return len(module.scenarios), None


def run_tests(module: CheckedModule) -> tuple[int, Diagnostic | None]:
    if not module.tests:
        return 0, None
    namespace = module_namespace(module)
    for count, test in enumerate(module.tests, 1):
        if diagnostic := run_native(namespace, test, str(module.path)):
            return count, diagnostic
    return len(module.tests), None


def run_sequences(module: CheckedModule) -> tuple[int, Diagnostic | None]:
    if not module.sequences:
        return 0, None
    checked: dict = {}
    namespace = module_namespace(module, checked)
    imported = {
        alias: module_namespace(child, checked) for alias, child in module.imported_modules.items()
    }
    imported.update(module.foreign_runtimes)
    for count, sequence in enumerate(module.sequences, 1):
        if issue := run_sequence(sequence, namespace, str(module.path), imported):
            return count, issue
    return len(module.sequences), None


def run_machines(module: CheckedModule) -> tuple[int, Diagnostic | None]:
    if not module.state_machines:
        return 0, None
    namespace = module_namespace(module)
    for count, machine in enumerate(module.state_machines):
        if issue := run_machine(machine, namespace, str(module.path)):
            return count, issue
    return len(module.state_machines), None


def run_fuzz_plans(module: CheckedModule, z3: SolverInput) -> tuple[int, Diagnostic | None]:
    if not module.fuzz:
        return 0, None
    total = 0
    namespace = module_namespace(module)
    for plan in module.fuzz:
        try:
            count, diagnostic = run_fuzz(plan, namespace, z3, str(module.path))
        except VerificationError as error:
            return total, error.diagnostic(
                module.path, target=plan.function, line=error.line or plan.line
            )
        total += count
        if diagnostic is not None:
            return total, diagnostic
    return total, None


def run_simulations(module: CheckedModule, z3: SolverInput) -> tuple[int, Diagnostic | None]:
    if not module.simulations:
        return 0, None
    total = 0
    namespace = module_namespace(module)
    for plan in module.simulations:
        count, issue = run_simulation(plan, namespace, str(module.path), z3=z3)
        total += count
        if issue is not None:
            return total, issue
    return total, None


def execution_order(roots: list[CheckedModule]) -> list[CheckedModule]:
    ordered = {}
    fingerprints = {}

    def include(module: CheckedModule):
        if id(module) not in fingerprints:
            children = tuple((alias, include(child)) for alias, child in module.children.items())
            for dependency in module.linked_modules:
                include(dependency)
            key = module.path.resolve(), children
            fingerprints[id(module)] = key
            ordered.setdefault(key, module)
        return fingerprints[id(module)]

    for module in roots:
        include(module)
    return list(ordered.values())


def run_pipeline(checked: Scan, z3: SolverInput, counters: Counters, *, proof: bool = True) -> None:
    if checked.diagnostics:
        return
    active = checked.checked if proof else execution_order(checked.checked)
    stages = (
        *((("proofs", partial(verify_module, z3=z3)),) if proof else ()),
        ("examples", run_examples),
        ("scenarios", partial(run_scenarios, z3=z3)),
        ("state_machines", run_machines),
        ("sequences", run_sequences),
        ("fuzz_runs", partial(run_fuzz_plans, z3=z3)),
        ("tests", run_tests),
        ("simulations", partial(run_simulations, z3=z3)),
    )
    for metric, stage in stages:
        remaining = []
        for module in active:
            count, issue = stage(module)
            setattr(counters, metric, getattr(counters, metric) + count)
            if issue is None:
                remaining.append(module)
            elif expects_failure(module.expected, issue):
                checked.expected_failures += 1
            else:
                checked.diagnostics.append(issue)
                return
        active = execution_order(remaining) if metric == "proofs" else remaining
    if proof:
        active = _run_vacuity_stage(active, z3, checked, counters)
        if checked.diagnostics:
            return
    for module in active:
        if module.expected is not None:
            checked.diagnostics.append(
                Diagnostic(
                    "scenario",
                    f"Expected failure at {module.expected.stage!r}, but the test suite passed.",
                    spec=str(module.path),
                    witness={"kind": "scenario", "seed": 0},
                )
            )


def _run_vacuity_stage(
    active: list[CheckedModule], z3: SolverInput, checked: Scan, counters: Counters
) -> list[CheckedModule]:
    remaining = []
    for module in active:
        passed, total, issue = check_vacuity(module, z3)
        counters.stub_passed += passed
        counters.stub_total += total
        if issue is None:
            remaining.append(module)
        elif expects_failure(module.expected, issue):
            checked.expected_failures += 1
        else:
            checked.diagnostics.append(issue)
            return []
    return remaining
