"""Scalar and tagged optional terms for SMT lowering."""

import re
from dataclasses import dataclass, replace
from types import NoneType

from .errors import VerificationError
from .floating import COMPARE, FP64, mixed_compare, smt_float
from .safety import Requirement, fits, under
from .sequences import ALPHABET, UNARY, UNIT_LENGTH, decode, predicate_smt, smt_literal
from .value_types import (
    BUFFER,
    INTEGERS,
    OPTIONALS,
    IntWidth,
    NamedType,
    OptionalType,
    Sort,
    Value,
    annotation_name,
    optional_type,
    payload_type,
)

OPTION_SUFFIX = {kind: payload.__name__ for kind, payload in OPTIONALS.items()}
SCALAR_SMT = {
    **dict.fromkeys(INTEGERS, "Int"),
    bool: "Bool",
    str: "String",
    bytes: "String",
    float: FP64,
    BUFFER: "(Seq Int)",
}
SMT_SORTS = {**SCALAR_SMT, **{kind: "Maybe" + name.title() for kind, name in OPTION_SUFFIX.items()}}
DATATYPES = (
    "(declare-datatypes () ("
    + " ".join(
        f"({SMT_SORTS[kind]} (none_{name}) (some_{name} (value_{name} {SCALAR_SMT[OPTIONALS[kind]]})))"
        for kind, name in OPTION_SUFFIX.items()
    )
    + "))\n"
)
INTEGER_LITERAL = re.compile(r"(?:[0-9]+|\(- [0-9]+\))")


def smt_sort(sort: Sort) -> str:
    if isinstance(sort, NamedType):
        return f"record_{sort.name}"
    if isinstance(sort, OptionalType):
        return f"MaybeRecord_{sort.payload.name}"
    return SMT_SORTS[sort]


def option_suffix(sort: Sort) -> str:
    return f"record_{sort.payload.name}" if isinstance(sort, OptionalType) else OPTION_SUFFIX[sort]


def optional_declaration(payload: NamedType) -> str:
    kind = OptionalType(payload)
    suffix = option_suffix(kind)
    return (
        f"(declare-datatype {smt_sort(kind)} "
        f"((none_{suffix}) (some_{suffix} (value_{suffix} {smt_sort(payload)}))))\n"
    )


@dataclass(frozen=True)
class Term:
    sort: Sort
    smt: str
    checks: tuple[Requirement, ...] = ()
    nan_condition: str | None = None

    def without_checks(self) -> "Term":
        return replace(self, checks=())


def literal(value: Value) -> Term:
    if value is None:
        return Term(NoneType, "")
    if type(value) is bool:
        return Term(bool, "true" if value else "false")
    if type(value) in ALPHABET:
        return Term(type(value), smt_literal(value))
    if type(value) is float:
        return Term(float, smt_float(value))
    if type(value) is list:
        return buffer_term([literal(item) for item in value])
    return Term(int, str(value) if value >= 0 else f"(- {-value})")


def buffer_term(values: list[Term]) -> Term:
    integers = [require(value, int) for value in values]
    if not integers:
        return Term(BUFFER, "(as seq.empty (Seq Int))")
    pieces = " ".join(f"(seq.unit {value.smt})" for value in integers)
    expression = pieces if len(integers) == 1 else f"(seq.++ {pieces})"
    return Term(BUFFER, expression, tuple(check for value in values for check in value.checks))


def require(term: Term, kind: Sort, line: int | None = None) -> Term:
    if term.sort == kind:
        return term
    if term.sort in INTEGERS and kind in INTEGERS:
        checks = (fits(term.smt, kind, line),) if isinstance(kind, IntWidth) else ()
        return Term(kind, term.smt, term.checks + checks)
    if (payload := payload_type(kind)) is not None:
        suffix = option_suffix(kind)
        if term.sort is NoneType:
            return Term(kind, f"none_{suffix}", term.checks)
        if term.sort == payload:
            return Term(kind, f"(some_{suffix} {term.smt})", term.checks)
    raise VerificationError(
        f"Expected {annotation_name(kind)}, got {annotation_name(term.sort)}.", line=line
    )


def byte_literal(term: Term, kind: Sort, line: int) -> Term:
    if kind not in {bytes, bytes | None} or term.sort is not str or not term.smt.startswith('"'):
        return term
    try:
        payload = decode(term.smt, str).encode("utf-8")
    except UnicodeError as error:
        raise VerificationError(
            "Text fixture is not encodable as UTF-8 bytes.", line=line
        ) from error
    value = literal(payload)
    return Term(value.sort, value.smt, term.checks)


def is_none(term: Term) -> Term:
    if term.sort is NoneType:
        return Term(bool, "true", term.checks)
    if payload_type(term.sort) is not None:
        return Term(bool, f"(= {term.smt} none_{option_suffix(term.sort)})", term.checks)
    return Term(bool, "false", term.checks)


def present(term: Term) -> Term:
    """Project a payload on a control-flow branch that established presence."""
    return Term(
        payload_type(term.sort), f"(value_{option_suffix(term.sort)} {term.smt})", term.checks
    )


def sequence_checks(term: Term) -> tuple[Requirement, ...]:
    optional = payload_type(term.sort) is not None
    payload = present(term) if optional else term
    if payload.sort not in ALPHABET:
        return ()
    bound = Requirement(
        f"(str.in_re {payload.smt} {ALPHABET[payload.sort]})", "Invalid sequence value.", None
    )
    return under((bound,), f"(not {is_none(term).smt})") if optional else (bound,)


def unary(operator: str, operand: Term, line: int | None = None) -> Term:
    sort = bool if operator == "not" else int
    require(operand, sort, line)
    if operator == "not" and operand.smt in {"true", "false"}:
        return Term(bool, "false" if operand.smt == "true" else "true", operand.checks)
    return Term(sort, f"({operator} {operand.smt})", operand.checks)


def equal(left: Term, right: Term, line: int | None) -> Term:
    if left.sort is NoneType:
        check = is_none(right)
        return replace(check, checks=left.checks + check.checks)
    if right.sort is NoneType:
        check = is_none(left)
        return replace(check, checks=check.checks + right.checks)
    if left.sort in INTEGERS and right.sort in INTEGERS:
        return scalar_equality(left, right)
    if (same := numeric_comparison("=", left, right)) is not None:
        return same
    if float | None in {left.sort, right.sort}:
        return optional_float_equal(left, right, line)
    if isinstance(left.sort, (NamedType, OptionalType)) or isinstance(
        right.sort, (NamedType, OptionalType)
    ):
        raise VerificationError("Compare declared record fields individually.", line=line)
    if left.sort in OPTIONALS:
        right = require(right, left.sort, line)
    else:
        left = require(left, right.sort, line)
    return scalar_equality(left, right)


def scalar_equality(left: Term, right: Term) -> Term:
    values = (left.smt, right.smt)
    checks = left.checks + right.checks
    if all(INTEGER_LITERAL.fullmatch(value) for value in values):
        integers = [int(value) if value.isdecimal() else -int(value[3:-1]) for value in values]
        return Term(bool, "true" if integers[0] == integers[1] else "false", checks)
    if all(value in {"true", "false"} or value.startswith('"') for value in values):
        return Term(bool, "true" if left.smt == right.smt else "false", checks)
    return Term(bool, f"(= {left.smt} {right.smt})", left.checks + right.checks)


def optional_float_equal(left: Term, right: Term, line: int | None) -> Term:
    left = require(left, float | None, line)
    right = require(right, float | None, line)
    l_none, r_none = is_none(left).smt, is_none(right).smt
    payload_equal = f"(fp.eq {present(left).smt} {present(right).smt})"
    smt = f"(ite {l_none} {r_none} (and (not {r_none}) {payload_equal}))"
    return Term(bool, smt, left.checks + right.checks)


def numeric_comparison(operator: str, left: Term, right: Term) -> Term | None:
    if float not in {left.sort, right.sort}:
        return None
    if left.sort is float and right.sort is float:
        nan_condition = left.nan_condition or right.nan_condition
        if operator == "=" and left.smt == right.smt and nan_condition is not None:
            smt = f"(not {nan_condition})"
        else:
            smt = f"({COMPARE[operator]} {left.smt} {right.smt})"
    elif left.sort in INTEGERS or right.sort in INTEGERS:
        smt = mixed_compare(operator, left.smt, right.smt, float_left=left.sort is float)
    else:
        return None
    return Term(bool, smt, left.checks + right.checks)


def binary(operator: str, left: Term, right: Term, line: int | None = None) -> Term:
    if operator in {"==", "!="}:
        same = equal(left, right, line)
        return unary("not", same) if operator == "!=" else same
    if operator == "+" and left.sort in ALPHABET:
        require(right, left.sort, line)
        return Term(left.sort, f"(str.++ {left.smt} {right.smt})", left.checks + right.checks)
    if (
        operator in COMPARE
        and (comparison := numeric_comparison(operator, left, right)) is not None
    ):
        return comparison
    arithmetic = operator in {"+", "-", "*"}
    logical = operator in {"and", "or", "=>"}
    operands = bool if logical else int
    require(left, operands, line)
    require(right, operands, line)
    condition = {"and": left.smt, "=>": left.smt, "or": f"(not {left.smt})"}.get(operator)
    right_checks = right.checks if condition is None else under(right.checks, condition)
    return Term(
        int if arithmetic else bool,
        f"({operator} {left.smt} {right.smt})",
        left.checks + right_checks,
    )


def sequence_call(operator: str, args: list[Term], line: int) -> Term:
    if operator == "len" and len(args) == 1 and args[0].sort == BUFFER:
        return Term(int, f"(seq.len {args[0].smt})", args[0].checks)
    count = 1 if operator in UNARY | {"len"} else 2
    if len(args) != count or args[0].sort not in ALPHABET:
        raise VerificationError(f"{operator} requires {count} str or bytes argument(s).", line=line)
    first = args[0]
    if operator == "len":
        return Term(int, f"(div (str.len {first.smt}) {UNIT_LENGTH[first.sort]})", first.checks)
    smt = [require(arg, first.sort, line).smt for arg in args]
    return Term(
        bool, predicate_smt(operator, first.sort, smt), tuple(c for arg in args for c in arg.checks)
    )


def conjunction(terms: list[Term]) -> Term:
    result = literal(True)
    for term in terms:
        result = term if result.smt == "true" and not result.checks else binary("and", result, term)
    return result


def conditional(test: Term, yes: Term, no: Term, line: int) -> Term:
    require(test, bool, line)
    if yes.sort is NoneType and no.sort is NoneType:
        return Term(
            NoneType,
            "",
            test.checks + under(yes.checks, test.smt) + under(no.checks, f"(not {test.smt})"),
        )
    kinds = {yes.sort, no.sort}
    kind = no.sort
    if payload_type(yes.sort) is not None or payload_type(no.sort) is not None:
        kind = yes.sort if payload_type(yes.sort) is not None else no.sort
    elif NoneType in kinds:
        kind = optional_type(next(iter(kinds - {NoneType}))) or kind
    elif kinds <= INTEGERS and yes.sort != no.sort:
        kind = int
    yes = require(yes, kind, line)
    no = require(no, kind, line)
    checks = test.checks + under(yes.checks, test.smt) + under(no.checks, f"(not {test.smt})")
    return Term(kind, f"(ite {test.smt} {yes.smt} {no.smt})", checks)
