"""Build and discharge proof obligations for the analyzed source."""

import re
import subprocess
from dataclasses import dataclass
from types import NoneType

from verifiedmark import Diagnostic

from .contract import Expression
from .document import FunctionSpec
from .errors import VerificationError
from .logic import DATATYPES, SMT_SORTS, Term, binary, conjunction, literal, unary
from .sequences import ALPHABET, decode
from .source import ReturnPath
from .value_types import Port, Value

MODEL_VALUE = re.compile(
    r"\((arg[0-9]+)\s+(true|false|[0-9]+|\(- [0-9]+\)|none_(?:int|bool)"
    r'|\(some_(?:int|bool) (?:true|false|[0-9]+|\(- [0-9]+\))\)|"[0-9a-f]*")\)'
)


@dataclass(frozen=True)
class Obligation:
    postcondition: Term
    line: int
    message: str = "Implementation violates the postcondition."


@dataclass(frozen=True)
class Proof:
    names: dict[str, Term]
    given: Term
    obligations: list[Obligation]
    contract_file: str | None = None


def parameters(spec: FunctionSpec) -> dict[str, Term]:
    return {
        param.name: (
            literal(None) if param.annotation is NoneType else Term(param.annotation, f"arg{index}")
        )
        for index, param in enumerate(spec.signature.parameters.values())
        if not isinstance(param.annotation, Port)
    }


def build_proof(
    spec: FunctionSpec, names: dict[str, Term], paths: list[ReturnPath], constants: dict[str, Value]
) -> Proof:
    environment = {**{name: literal(value) for name, value in constants.items()}, **names}
    given = []
    obligations = []
    for clause in spec.function.contracts:
        if clause.kind == "given":
            given.append(Expression(clause.expression, environment, clause.line).parse())
            continue
        condition = (
            Expression(clause.condition, environment, clause.line).parse()
            if clause.condition
            else None
        )
        branches = []
        for path in paths:
            post = Expression(
                clause.expression, {**environment, "result": path.value}, clause.line
            ).parse()
            assumptions = list(path.guards)
            if condition is not None:
                assumptions.append(condition)
            branches.append(binary("=>", conjunction(assumptions), post))
        obligations.append(Obligation(conjunction(branches), clause.line))
    return Proof(names, conjunction(given), obligations)


def query(z3: str, script: str) -> str:
    try:
        process = subprocess.run(
            [z3, "-in", "-smt2"],
            input=script,
            text=True,
            capture_output=True,
            timeout=8,
            check=False,
        )
    except OSError as error:
        raise VerificationError(
            f"Could not run Z3 ({z3!r}): {error.strerror}.", stage="tool"
        ) from error
    except subprocess.TimeoutExpired as error:
        raise VerificationError("Z3 exceeded its time limit.", stage="proof") from error
    output = process.stdout.strip()
    if process.returncode or process.stderr or "(error" in output:
        detail = (process.stderr.strip() or output).splitlines()
        raise VerificationError(
            f"Z3 failed: {detail[0] if detail else process.returncode}", stage="tool"
        )
    return output


def status(z3: str, script: str) -> str:
    result = query(z3, f"{script}(check-sat)\n")
    if result == "unknown":
        raise VerificationError("Z3 could not decide the obligation.", stage="proof")
    if result not in {"sat", "unsat"}:
        raise VerificationError("Invalid status returned by Z3.", stage="tool")
    return result


def model(z3: str, script: str, names: dict[str, Term]) -> dict:
    parameters = {term.smt for term in names.values() if term.sort is not NoneType}
    if not parameters:
        return dict.fromkeys(names)
    terms = " ".join(sorted(parameters))
    output = query(z3, f"{script}(check-sat)\n(get-value ({terms}))\n")
    values = dict(MODEL_VALUE.findall(output))
    if not output.startswith("sat\n") or set(values) != parameters:
        raise VerificationError("Could not decode the Z3 counterexample.", stage="tool")
    return {
        name: None if term.sort is NoneType else model_value(values[term.smt], term.sort)
        for name, term in names.items()
    }


def model_value(raw: str, sort) -> Value | list[int]:
    if sort in ALPHABET:
        return decode(raw, sort)
    if raw in {"none_int", "none_bool"}:
        return None
    if raw.startswith("(some_"):
        raw = raw.split(" ", 1)[1][:-1]
    if raw in {"true", "false"}:
        return raw == "true"
    return -int(raw[3:-1]) if raw.startswith("(- ") else int(raw)


def prove(proof: Proof, z3: str, spec: str, name: str) -> Diagnostic | None:
    declarations = "".join(
        f"(declare-const {term.smt} {SMT_SORTS[term.sort]})\n"
        for term in proof.names.values()
        if term.sort is not NoneType
    )
    base = (
        "(set-logic ALL)\n(set-option :timeout 5000)\n(set-option :smt.random_seed 0)\n"
        f"{DATATYPES}{declarations}{sequence_domains(proof.names)}(assert {proof.given.smt})\n"
    )
    if status(z3, base) == "unsat":
        return Diagnostic(
            "proof",
            "Given clauses are unsatisfiable.",
            spec=spec,
            file=proof.contract_file,
            target=name,
        )
    for obligation in proof.obligations:
        counterexample = f"{base}(assert {unary('not', obligation.postcondition).smt})\n"
        if status(z3, counterexample) == "sat":
            return Diagnostic(
                "proof",
                obligation.message,
                spec=spec,
                file=proof.contract_file,
                target=name,
                line=obligation.line,
                witness={"kind": "smt", "inputs": model(z3, counterexample, proof.names)},
            )
    return None


def sequence_domains(names: dict[str, Term]) -> str:
    return "".join(
        f"(assert (str.in_re {term.smt} {ALPHABET[term.sort]}))\n"
        for term in names.values()
        if term.sort in ALPHABET
    )
