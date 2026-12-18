"""The two scalar sorts supported by the draft verifier."""

from dataclasses import dataclass

from .errors import VerificationError


@dataclass(frozen=True)
class Term:
    sort: type[int] | type[bool]
    smt: str


def literal(value: int | bool) -> Term:
    if type(value) is bool:
        return Term(bool, "true" if value else "false")
    return Term(int, str(value) if value >= 0 else f"(- {-value})")


def require(term: Term, kind: type, line: int | None = None) -> Term:
    if term.sort is not kind:
        raise VerificationError(f"Expected {kind.__name__}, got {term.sort.__name__}.", line=line)
    return term


def unary(operator: str, operand: Term, line: int | None = None) -> Term:
    sort = bool if operator == "not" else int
    require(operand, sort, line)
    return Term(sort, f"({operator} {operand.smt})")


def binary(operator: str, left: Term, right: Term, line: int | None = None) -> Term:
    if operator in {"==", "!="}:
        require(right, left.sort, line)
        equal = Term(bool, f"(= {left.smt} {right.smt})")
        return unary("not", equal) if operator == "!=" else equal
    arithmetic = operator in {"+", "-", "*"}
    logical = operator in {"and", "or", "=>"}
    operands = bool if logical else int
    require(left, operands, line)
    require(right, operands, line)
    return Term(int if arithmetic else bool, f"({operator} {left.smt} {right.smt})")


def conjunction(terms: list[Term]) -> Term:
    if not terms:
        return literal(True)
    if len(terms) == 1:
        return terms[0]
    return Term(bool, "(and " + " ".join(term.smt for term in terms) + ")")


def conditional(test: Term, yes: Term, no: Term, line: int) -> Term:
    require(test, bool, line)
    require(no, yes.sort, line)
    return Term(yes.sort, f"(ite {test.smt} {yes.smt} {no.smt})")
