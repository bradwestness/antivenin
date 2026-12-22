"""Build and discharge proof obligations for the analyzed source."""

from dataclasses import dataclass
from inspect import Signature
from pathlib import Path
from types import NoneType

from verifiedmark import Diagnostic

from .arithmetic import boundary_checks
from .contract import Expression
from .document import FunctionSpec
from .errors import IndeterminateDiagnostic, SolverIndeterminate, VerificationError
from .indexed import collection_definitions
from .integer_smt import UNBOUNDED_BIT_OPERATIONS
from .invariants import RecordModel
from .logic import DATATYPES, Term, binary, conjunction, literal, sequence_checks, smt_sort, unary
from .records import named_declarations
from .safety import Requirement, under
from .smt_model import decode_value, expressions, read_values
from .solver import SolverInput, query, status
from .source import ReturnPath
from .value_types import NamedType, OptionalType, Port, Value, report_value


@dataclass(frozen=True)
class Obligation:
    postcondition: Term
    line: int | None
    message: str = "Implementation violates the postcondition."
    source_file: str | None = None
    claim: str | None = None


@dataclass(frozen=True)
class Proof:
    names: dict[str, Term]
    given: Term
    obligations: list[Obligation]
    contract_file: str | None = None
    overflow: str = "unbounded"
    entry_checks: tuple[Obligation, ...] = ()
    records: RecordModel | None = None
    host_terms: tuple[Term, ...] = ()
    assumptions: tuple[Term, ...] = ()
    given_line: int | None = None

    @property
    def symbols(self) -> tuple[Term, ...]:
        return (*self.names.values(), *self.host_terms)


def parameters(spec: FunctionSpec) -> dict[str, Term]:
    return signature_parameters(spec.signature)


def signature_parameters(signature: Signature) -> dict[str, Term]:
    return {
        param.name: (
            literal(None) if param.annotation is NoneType else Term(param.annotation, f"arg{index}")
        )
        for index, param in enumerate(signature.parameters.values())
        if not isinstance(param.annotation, Port)
    }


def build_proof(
    spec: FunctionSpec,
    names: dict[str, Term],
    paths: list[ReturnPath],
    constants: dict[str, Value],
    *,
    body_checks: list[Requirement] | None = None,
    source: Path | None = None,
    records: RecordModel | None = None,
    host_terms: tuple[Term, ...] = (),
    assumptions: tuple[Term, ...] = (),
) -> Proof:
    environment = {**{name: literal(value) for name, value in constants.items()}, **names}
    schema = records.records if records is not None else None
    given, entry_checks = preconditions(spec, environment, records)
    obligations = obligations_for(body_checks or (), source, given=given.smt)
    obligations.extend(record_exits(paths, records, spec.function.line))
    for clause in spec.function.contracts:
        if clause.kind == "given":
            continue
        condition = (
            Expression(clause.condition, environment, clause.line, spec.overflow, schema).parse()
            if clause.condition
            else None
        )
        branches = []
        for path in paths:
            post = Expression(
                clause.expression,
                {**environment, "result": path.value},
                clause.line,
                spec.overflow,
                schema,
                allow_old=True,
            ).parse()
            guards = list(path.guards)
            if condition is not None:
                guards.append(condition)
            branches.append(binary("=>", conjunction(guards), post))
        guarantee = conjunction(branches)
        obligations.extend(obligations_for(guarantee.checks))
        claim = clause.expression
        if clause.condition:
            claim = f"When {clause.condition}, returns {claim}"
        obligations.append(Obligation(guarantee.without_checks(), clause.line, claim=claim))
    return Proof(
        names,
        given,
        obligations,
        overflow=spec.overflow,
        entry_checks=entry_checks,
        records=records,
        host_terms=host_terms,
        assumptions=assumptions,
        given_line=next(
            (clause.line for clause in spec.function.contracts if clause.kind == "given"),
            spec.function.line,
        ),
    )


def preconditions(
    spec: FunctionSpec, environment: dict[str, Term], records: RecordModel | None
) -> tuple[Term, tuple[Obligation, ...]]:
    given = []
    checks = []
    for clause in spec.function.contracts:
        if clause.kind == "given":
            schema = records.records if records is not None else None
            term = Expression(
                clause.expression, environment, clause.line, spec.overflow, schema
            ).parse()
            checks.extend(under(term.checks, conjunction(given).smt))
            given.append(term.without_checks())
    return conjunction(given), tuple(obligations_for(checks))


def record_exits(
    paths: list[ReturnPath], records: RecordModel | None, line: int
) -> list[Obligation]:
    if records is None:
        return []
    checks = []
    for path in paths:
        if isinstance(path.value.sort, (NamedType, OptionalType)):
            requirements = tuple(records.constraints(path.value, line))
            checks.extend(under(requirements, conjunction(list(path.guards)).smt))
    return obligations_for(checks)


def obligations_for(
    checks: list[Requirement] | tuple[Requirement, ...],
    source: Path | None = None,
    *,
    given: str = "true",
) -> list[Obligation]:
    facts = conjuncts(given) if any(check.alternative for check in checks) else []
    return [
        Obligation(
            Term(bool, requirement_formula(check, facts)),
            check.line,
            check.message,
            str(source) if source else None,
        )
        for check in dict.fromkeys(checks)
    ]


def conjuncts(formula: str) -> list:
    """Collect facts asserted by a conjunction without descending into other operators."""
    pending = expressions(formula)
    facts = []
    while pending:
        fact = pending.pop()
        facts.append(fact)
        if isinstance(fact, list) and fact and fact[0] == "and":
            pending.extend(fact[1:])
    return facts


def requirement_formula(check: Requirement, facts: list) -> str:
    alternative = check.alternative
    if alternative is not None and expressions(alternative.assumption)[0] in facts:
        return alternative.formula
    return check.formula


def model(z3: SolverInput, script: str, proof: Proof) -> dict:
    names = proof.names
    parameters = {term.smt for term in names.values() if term.sort is not NoneType}
    if not parameters:
        return dict.fromkeys(names)
    terms = " ".join(sorted(parameters))
    output = query(z3, f"{script}(check-sat)\n(get-value ({terms}))\n")
    records = proof.records.records if proof.records is not None else {}
    values = read_values(output, parameters)
    try:
        return {
            name: None
            if term.sort is NoneType
            else report_value(decode_value(values[term.smt], term.sort, records))
            for name, term in names.items()
        }
    except (TypeError, ValueError, KeyError) as error:
        raise VerificationError(
            "Could not decode the typed Z3 counterexample.", stage="tool"
        ) from error


def prove(proof: Proof, z3: SolverInput, spec: str, name: str) -> Diagnostic | None:
    declarations = "".join(
        f"(declare-const {term.smt} {smt_sort(term.sort)})\n"
        for term in proof.symbols
        if term.sort is not NoneType
    )
    records = proof.records.records if proof.records is not None else {}
    record_declarations = named_declarations(records)
    used_smt = " ".join(
        [
            proof.given.smt,
            *(term.smt for term in proof.assumptions),
            *(ob.postcondition.smt for ob in proof.entry_checks),
            *(ob.postcondition.smt for ob in proof.obligations),
        ]
    )
    collections = collection_definitions(used_smt)
    base = (
        "(set-logic ALL)\n(set-option :smt.random_seed 0)\n"
        f"{DATATYPES}{UNBOUNDED_BIT_OPERATIONS}{collections}{record_declarations}{declarations}{sequence_domains(proof.symbols)}"
        f"(assert {integer_domains(proof).smt})\n"
    )
    if issue := prove_obligations(proof.entry_checks, base, proof, z3, spec, name):
        return issue
    base += f"(assert {proof.given.smt})\n"
    try:
        verdict = status(z3, base)
    except SolverIndeterminate as error:
        return IndeterminateDiagnostic(
            "proof",
            f"{error} Checking whether the input domain admits any values.",
            spec=spec,
            file=proof.contract_file or spec,
            target=name,
            line=proof.given_line or next((item.line for item in proof.obligations), None),
        )
    if verdict == "unsat":
        return Diagnostic(
            "proof",
            "Given clauses are unsatisfiable.",
            spec=spec,
            file=proof.contract_file,
            target=name,
        )
    if proof.assumptions:
        base += "".join(f"(assert {term.smt})\n" for term in proof.assumptions)
    return prove_obligations(proof.obligations, base, proof, z3, spec, name)


def prove_obligations(obligations, base, proof, z3, spec, name) -> Diagnostic | None:
    for obligation in obligations:
        counterexample = f"{base}(assert {unary('not', obligation.postcondition).smt})\n"
        try:
            if status(z3, counterexample, cacheable=True) == "unsat":
                continue
            inputs = model(z3, counterexample, proof)
        except SolverIndeterminate as error:
            claim = obligation.claim or obligation.message
            return IndeterminateDiagnostic(
                "proof",
                f"{error} Checking: {claim}",
                spec=spec,
                file=obligation.source_file or proof.contract_file or spec,
                target=name,
                line=obligation.line,
            )
        return Diagnostic(
            "proof",
            obligation.message,
            spec=spec,
            file=obligation.source_file or proof.contract_file,
            target=name,
            line=obligation.line,
            witness={"kind": "smt", "inputs": inputs},
        )
    return None


def integer_domains(proof: Proof) -> Term:
    records = proof.records
    return conjunction(
        [
            Term(bool, check.formula)
            for term in proof.symbols
            for check in (
                records.constraints(term)
                if records is not None and isinstance(term.sort, (NamedType, OptionalType))
                else boundary_checks(term, proof.overflow)
            )
        ]
    )


def sequence_domains(symbols: tuple[Term, ...]) -> str:
    return "".join(
        f"(assert {check.formula})\n" for term in symbols for check in sequence_checks(term)
    )
