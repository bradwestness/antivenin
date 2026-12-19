"""Measure deterministic mutations of standalone, pure Python modules."""

import ast
from collections.abc import Iterator, Set
from dataclasses import dataclass, replace
from types import NoneType
from typing import TYPE_CHECKING

from .document import FunctionSpec
from .errors import VerificationError
from .execution import run_pipeline, verify_module
from .logic import Term
from .module_proofs import analyze_functions, compile_proofs
from .proof import Obligation, prove
from .python_module import parse_python
from .solver import Solver, SolverInput

if TYPE_CHECKING:
    from .verification import CheckedModule

MAX_MUTANTS = 16
OPERATORS = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
}


@dataclass(frozen=True)
class MutationInput:
    source: bytes
    specs: tuple[FunctionSpec, ...]


@dataclass(frozen=True)
class SurvivingMutant:
    spec: str
    function: str
    inputs: dict | None = None


@dataclass
class MutationStats:
    killed: int = 0
    survived: int = 0
    equivalent: int = 0
    skipped: int = 0
    truncated: int = 0
    ineligible_modules: int = 0

    @property
    def total(self) -> int:
        return self.killed + self.survived


def sites(function: ast.FunctionDef) -> Iterator[tuple[ast.AST, str, object]]:
    for statement in function.body:
        for node in ast.walk(statement):
            match node:
                case ast.BinOp(op=operator) if type(operator) in OPERATORS:
                    yield node, "op", OPERATORS[type(operator)]()
                case ast.Compare(ops=[operator]) if type(operator) in OPERATORS:
                    yield node, "ops", [OPERATORS[type(operator)]()]
                case ast.Constant(value=bool(value)):
                    yield node, "value", not value


def mutants(source: bytes, exports: Set[str], stats: MutationStats) -> Iterator[tuple[str, bytes]]:
    tree = ast.parse(source)
    mutations = [
        (function.name, node, field, replacement)
        for function in tree.body
        if isinstance(function, ast.FunctionDef) and function.name in exports
        for node, field, replacement in sites(function)
    ]
    stats.truncated += max(0, len(mutations) - MAX_MUTANTS)
    for name, node, field, replacement in mutations[:MAX_MUTANTS]:
        old = getattr(node, field)
        setattr(node, field, replacement)
        changed = ast.unparse(tree).encode()
        setattr(node, field, old)
        yield name, changed


def compile_mutant(module: "CheckedModule", data: MutationInput, source: bytes):
    if module.model is None:
        return None
    paired = module.path.with_name(module.path.name.removesuffix(".v.md"))
    artifact = parse_python(source, str(paired))
    model = replace(module.model, records=artifact.records, source_constants=artifact.constants)
    functions, helpers, proofs, issues = analyze_functions(
        module.path,
        paired,
        data.specs,
        artifact.functions,
        model,
        {},
        set(),
        native=False,
        borrowed=set(),
    )
    if issues:
        return None
    compiled, exports, issues = compile_proofs(
        module.path, paired, data.specs, functions, model, [], proofs, native=False
    )
    if issues:
        return None
    return replace(
        module, code=artifact.code, proofs=compiled, exports=exports, records=artifact.records
    )


def classify(
    module: "CheckedModule", candidate: "CheckedModule", name: str, z3: SolverInput
) -> tuple[str, SurvivingMutant | None]:
    _, issue = verify_module(candidate, z3)
    if issue is not None:
        return ("killed" if issue.witness is not None else "skipped"), None

    concrete = concrete_failure(candidate, z3)
    if concrete is not None:
        return concrete, None

    original = module.exports[name].result
    changed = candidate.exports[name].result
    if original.sort is NoneType:
        return "equivalent", None
    base = module.proofs[name]
    equality = Term(bool, f"(= {original.smt} {changed.smt})")
    equivalence = replace(base, obligations=[Obligation(equality, None)])
    difference = prove(equivalence, z3, str(module.path), name)
    if difference is None:
        return "equivalent", None
    if difference.witness is None:
        return "skipped", None

    inputs = difference.witness.get("inputs") if isinstance(difference.witness, dict) else None
    return "survived", SurvivingMutant(str(module.path), name, inputs)


def concrete_failure(candidate: "CheckedModule", z3: SolverInput) -> str | None:
    from .verification import Counters, Scan

    checked = Scan(checked=[candidate], count=1)
    try:
        run_pipeline(checked, z3, Counters(), proof=False)
    except VerificationError:
        return "skipped"
    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
        return "killed"
    if any(diagnostic.stage not in {"scenario", "simulate"} for diagnostic in checked.diagnostics):
        return "skipped"
    return "killed" if checked.diagnostics else None


def measure_mutation_details(
    modules: list["CheckedModule"], z3: SolverInput
) -> tuple[MutationStats, list[SurvivingMutant]]:
    if isinstance(z3, Solver):
        z3 = replace(z3, cache=None, cache_scope="")
    stats = MutationStats()
    survivors: list[SurvivingMutant] = []
    for module in modules:
        if (data := module.mutation) is None:
            stats.ineligible_modules += 1
            continue
        for name, source in mutants(data.source, module.exports.keys(), stats):
            try:
                candidate = compile_mutant(module, data, source)
                outcome, survivor = (
                    classify(module, candidate, name, z3)
                    if candidate is not None
                    else ("skipped", None)
                )
            except VerificationError:
                outcome, survivor = "skipped", None
            setattr(stats, outcome, getattr(stats, outcome) + 1)
            if survivor is not None:
                survivors.append(survivor)
    return stats, survivors


def measure_mutation(modules: list["CheckedModule"], z3: SolverInput) -> MutationStats:
    stats, _ = measure_mutation_details(modules, z3)
    return stats
