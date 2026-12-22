"""Stage 10 trivial-stub non-vacuity checks (VerifiedMark Core 0.5 §6.5 & §12)."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from verifiedmark import Diagnostic

from .document import FunctionSpec
from .errors import IndeterminateDiagnostic, VerificationError
from .fuzz import run_fuzz
from .interaction import run_sequence
from .logic import Term, equal, literal, require
from .proof import Obligation, build_proof, prove, signature_parameters
from .scenarios import run_scenario
from .simulation import run_simulation
from .solver import Solver, SolverInput
from .source import ReturnPath
from .state_machine import run_machine
from .value_types import IntWidth, Sort, Value

if TYPE_CHECKING:
    from .verification import CheckedModule

TRIVIAL_STUBS: dict[Sort, tuple[tuple[Value, object], ...]] = {
    bool: ((True, True), (False, False)),
    int: ((0, 0),),
    IntWidth.I32: ((0, 0),),
    IntWidth.I64: ((0, 0),),
    str: (("", ""),),
    bytes: ((b"", ""),),
}


def check_vacuity(module: CheckedModule, z3: SolverInput) -> tuple[int, int, Diagnostic | None]:
    """Check non-Unchecked Behavior exports against Core 0.5 trivial constant stubs."""
    if module.document_kind != "behavior":
        return 0, 0, None
    stub_z3 = replace(z3, cache=None, cache_scope="") if isinstance(z3, Solver) else z3
    refuted = 0
    total = 0
    for spec in module.specs:
        if spec.function.unchecked_reason is not None:
            continue
        stubs = TRIVIAL_STUBS.get(spec.signature.return_annotation)
        if not stubs:
            continue
        total += 1
        if survivor := _find_surviving_stub(module, spec, stubs, stub_z3):
            actual = survivor[1]
            return (
                refuted,
                total,
                Diagnostic(
                    "vacuity",
                    f"Trivial constant stub returning {actual!r} satisfies all contracts and "
                    f"concrete checks for {spec.function.name!r}.",
                    spec=str(module.path),
                    target=spec.function.name,
                    line=spec.function.line,
                    witness={"kind": "vacuity", "actual": actual},
                ),
            )
        refuted += 1
    return refuted, total, None


def _find_surviving_stub(
    module: CheckedModule,
    spec: FunctionSpec,
    stubs: tuple[tuple[Value, object], ...],
    z3: SolverInput,
) -> tuple[Value, object] | None:
    for stub_value, witness_actual in stubs:
        if not _is_stub_refuted(module, spec, stub_value, z3):
            return stub_value, witness_actual
    return None


def _is_stub_refuted(
    module: CheckedModule, spec: FunctionSpec, stub_value: Value, z3: SolverInput
) -> bool:
    name = spec.function.name
    if _refuted_by_examples(module, name, stub_value):
        return True
    if _refuted_by_contracts(module, spec, stub_value, z3):
        return True
    if _refuted_by_concrete_runs(module, name, stub_value, z3):
        return True
    return _uniquely_pinned_to_stub(module, spec, stub_value, z3)


def _refuted_by_examples(module: CheckedModule, name: str, stub_value: Value) -> bool:
    for example in module.examples:
        if example.function != name:
            continue
        if (
            type(example.expected) is not type(stub_value)
            or example.expected != stub_value
            or example.stdout not in (None, b"")
            or example.stderr not in (None, b"")
        ):
            return True
    return False


def _refuted_by_contracts(
    module: CheckedModule, spec: FunctionSpec, stub_value: Value, z3: SolverInput
) -> bool:
    name = spec.function.name
    names = signature_parameters(spec.signature)
    stub_term = require(literal(stub_value), spec.signature.return_annotation)
    paths = [ReturnPath((), stub_term)]
    constants = module.model.constants if module.model is not None else {}
    if any(clause.kind != "given" for clause in spec.function.contracts):
        proof = build_proof(spec, names, paths, constants, records=module.model)
        if _proof_refutes(proof, z3, str(module.path), name):
            return True
    for interface in module.interfaces:
        if interface.target is not None:
            continue
        for method in interface.methods:
            if method.function.name != name:
                continue
            overlay = build_proof(
                method, names, paths, interface.constants, records=interface.model
            )
            if _proof_refutes(overlay, z3, str(module.path), f"{name} refines {interface.name}"):
                return True
    return False


def _uniquely_pinned_to_stub(
    module: CheckedModule, spec: FunctionSpec, stub_value: Value, z3: SolverInput
) -> bool:
    """Allow non-bool exact constant specs (e.g. Given len(x)==0; Returns result==0)."""
    ret_sort = spec.signature.return_annotation
    if ret_sort is bool or not any(clause.kind != "given" for clause in spec.function.contracts):
        return False
    names = signature_parameters(spec.signature)
    result_sym = Term(ret_sort, "vacuity_result")
    stub_term = require(literal(stub_value), ret_sort)
    constants = module.model.constants if module.model is not None else {}
    spec_proof = build_proof(
        spec, names, [ReturnPath((), result_sym)], constants, records=module.model
    )
    if not spec_proof.obligations:
        return False
    post_assumptions = tuple(ob.postcondition for ob in spec_proof.obligations)
    pinned = replace(
        spec_proof,
        host_terms=(*spec_proof.host_terms, result_sym),
        assumptions=(*spec_proof.assumptions, *post_assumptions),
        obligations=[
            Obligation(equal(result_sym, stub_term, spec.function.line), spec.function.line)
        ],
    )
    try:
        return prove(pinned, z3, str(module.path), spec.function.name) is None
    except VerificationError:
        return False


def _proof_refutes(proof, z3: SolverInput, spec_path: str, target: str) -> bool:
    if not proof.obligations:
        return False
    try:
        issue = prove(proof, z3, spec_path, target)
    except VerificationError:
        return False
    return issue is not None and not isinstance(issue, IndeterminateDiagnostic)


def _refuted_by_concrete_runs(
    module: CheckedModule, name: str, stub_value: Value, z3: SolverInput
) -> bool:
    if not (
        module.scenarios
        or module.state_machines
        or module.sequences
        or module.fuzz
        or module.simulations
    ):
        return False
    from .execution import module_namespace

    checked: dict = {}
    namespace = module_namespace(module, checked)
    namespace[name] = lambda *args, **kwargs: stub_value
    spec_path = str(module.path)
    if _any_scenario_fails(module, namespace, spec_path, z3):
        return True
    if _any_diagram_fails(module, namespace, checked, spec_path):
        return True
    return _any_fuzz_or_sim_fails(module, namespace, spec_path, z3)


def _any_scenario_fails(
    module: CheckedModule, namespace: dict, spec_path: str, z3: SolverInput
) -> bool:
    for scenario in module.scenarios:
        try:
            if run_scenario(namespace, scenario, spec_path, z3=z3) is not None:
                return True
        except (
            VerificationError,
            ArithmeticError,
            ValueError,
            TypeError,
            LookupError,
            RuntimeError,
        ):
            return True
    return False


def _any_diagram_fails(
    module: CheckedModule, namespace: dict, checked: dict, spec_path: str
) -> bool:
    from .execution import module_namespace

    for machine in module.state_machines:
        try:
            if run_machine(machine, namespace, spec_path) is not None:
                return True
        except (
            VerificationError,
            ArithmeticError,
            ValueError,
            TypeError,
            LookupError,
            RuntimeError,
        ):
            return True
    if module.sequences:
        imported = {
            alias: module_namespace(child, checked)
            for alias, child in module.imported_modules.items()
        }
        imported.update(module.foreign_runtimes)
        for sequence in module.sequences:
            try:
                if run_sequence(sequence, namespace, spec_path, imported) is not None:
                    return True
            except (
                VerificationError,
                ArithmeticError,
                ValueError,
                TypeError,
                LookupError,
                RuntimeError,
            ):
                return True
    return False


def _any_fuzz_or_sim_fails(
    module: CheckedModule, namespace: dict, spec_path: str, z3: SolverInput
) -> bool:
    for plan in module.fuzz:
        try:
            _, issue = run_fuzz(plan, namespace, z3, spec_path)
            if issue is not None:
                return True
        except (
            VerificationError,
            ArithmeticError,
            ValueError,
            TypeError,
            LookupError,
            RuntimeError,
        ):
            return True
    for plan in module.simulations:
        try:
            _, issue = run_simulation(plan, namespace, spec_path, z3=z3)
            if issue is not None:
                return True
        except (
            VerificationError,
            ArithmeticError,
            ValueError,
            TypeError,
            LookupError,
            RuntimeError,
        ):
            return True
    return False
