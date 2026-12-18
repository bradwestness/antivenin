"""Scalar and tagged optional terms for SMT lowering."""

from dataclasses import dataclass
from types import NoneType

from .errors import VerificationError
from .sequences import ALPHABET, UNIT_LENGTH, predicate_smt, smt_literal
from .value_types import OPTIONAL_BOOL, OPTIONAL_INT, OPTIONALS, SORT_NAMES, Sort, Value

OPTION_SUFFIX = {OPTIONAL_INT: "int", OPTIONAL_BOOL: "bool"}
SMT_SORTS = {
    int: "Int",
    bool: "Bool",
    OPTIONAL_INT: "MaybeInt",
    OPTIONAL_BOOL: "MaybeBool",
    str: "String",
    bytes: "String",
}
DATATYPES = (
    "(declare-datatypes () ((MaybeInt (none_int) (some_int (value_int Int))) "
    "(MaybeBool (none_bool) (some_bool (value_bool Bool)))))\n"
)


@dataclass(frozen=True)
class Term:
    sort: Sort
    smt: str


def literal(value: Value) -> Term:
    if value is None:
        return Term(NoneType, "")
    if type(value) is bool:
        return Term(bool, "true" if value else "false")
    if type(value) in ALPHABET:
        return Term(type(value), smt_literal(value))
    return Term(int, str(value) if value >= 0 else f"(- {-value})")


def require(term: Term, kind: Sort, line: int | None = None) -> Term:
    if term.sort == kind:
        return term
    if kind in OPTIONALS:
        suffix = OPTION_SUFFIX[kind]
        if term.sort is NoneType:
            return Term(kind, f"none_{suffix}")
        if term.sort is OPTIONALS[kind]:
            return Term(kind, f"(some_{suffix} {term.smt})")
    raise VerificationError(f"Expected {SORT_NAMES[kind]}, got {SORT_NAMES[term.sort]}.", line=line)


def is_none(term: Term) -> Term:
    if term.sort is NoneType:
        return literal(True)
    if term.sort in OPTIONALS:
        return Term(bool, f"(= {term.smt} none_{OPTION_SUFFIX[term.sort]})")
    return literal(False)


def present(term: Term) -> Term:
    """Project a payload on a control-flow branch that established presence."""
    return Term(OPTIONALS[term.sort], f"(value_{OPTION_SUFFIX[term.sort]} {term.smt})")


def unary(operator: str, operand: Term, line: int | None = None) -> Term:
    sort = bool if operator == "not" else int
    require(operand, sort, line)
    return Term(sort, f"({operator} {operand.smt})")


def equal(left: Term, right: Term, line: int | None) -> Term:
    if left.sort is NoneType:
        return is_none(right)
    if right.sort is NoneType:
        return is_none(left)
    if left.sort in OPTIONALS:
        right = require(right, left.sort, line)
    else:
        left = require(left, right.sort, line)
    return Term(bool, f"(= {left.smt} {right.smt})")


def binary(operator: str, left: Term, right: Term, line: int | None = None) -> Term:
    if operator in {"==", "!="}:
        same = equal(left, right, line)
        return unary("not", same) if operator == "!=" else same
    if operator == "+" and left.sort in ALPHABET:
        require(right, left.sort, line)
        return Term(left.sort, f"(str.++ {left.smt} {right.smt})")
    arithmetic = operator in {"+", "-", "*"}
    logical = operator in {"and", "or", "=>"}
    operands = bool if logical else int
    require(left, operands, line)
    require(right, operands, line)
    return Term(int if arithmetic else bool, f"({operator} {left.smt} {right.smt})")


def sequence_call(operator: str, args: list[Term], line: int) -> Term:
    count = 1 if operator in {"len", "is_empty", "is_ascii"} else 2
    if len(args) != count or args[0].sort not in ALPHABET:
        raise VerificationError(f"{operator} requires {count} str or bytes argument(s).", line=line)
    first = args[0]
    if operator == "len":
        return Term(int, f"(div (str.len {first.smt}) {UNIT_LENGTH[first.sort]})")
    smt = [require(arg, first.sort, line).smt for arg in args]
    return Term(bool, predicate_smt(operator, first.sort, smt))


def conjunction(terms: list[Term]) -> Term:
    if not terms:
        return literal(True)
    if len(terms) == 1:
        return terms[0]
    return Term(bool, "(and " + " ".join(term.smt for term in terms) + ")")


def conditional(test: Term, yes: Term, no: Term, line: int) -> Term:
    require(test, bool, line)
    if yes.sort is NoneType and no.sort is NoneType:
        return yes
    kinds = {yes.sort, no.sort}
    kind = no.sort
    if yes.sort in OPTIONALS or no.sort in OPTIONALS:
        kind = yes.sort if yes.sort in OPTIONALS else no.sort
    elif NoneType in kinds:
        kind = OPTIONAL_INT if int in kinds else OPTIONAL_BOOL
    yes = require(yes, kind, line)
    no = require(no, kind, line)
    return Term(kind, f"(ite {test.smt} {yes.smt} {no.smt})")
