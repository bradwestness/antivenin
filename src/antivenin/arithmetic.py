"""Lower integer operations while preserving Python evaluation and Core limits."""

from dataclasses import replace

from .floating import ARITHMETIC as FLOAT_OPERATIONS
from .floating import python_remainder, remainder_nan
from .integer_smt import operation as unbounded_bitwise
from .logic import Term, binary, is_none, present, require
from .safety import Requirement, fits, under
from .value_types import BUFFER, OPTIONALS, IntWidth, Sort, Value, accepts

BITWISE = {"&": "bvand", "|": "bvor", "^": "bvxor", "<<": "bvshl", ">>": "bvashr"}
ARITHMETIC = {"+", "-", "*", "/", "//", "%", *BITWISE}


def boundary_width(kind: Sort, mode: str) -> IntWidth | None:
    if isinstance(kind, IntWidth):
        return kind
    return IntWidth.I64 if kind is int and mode != "unbounded" else None


def narrower_overflow(parent: str, child: str) -> bool:
    return parent == "unbounded" or parent == child


def at_boundary(term: Term, kind: Sort, mode: str, line: int) -> Term:
    value = require(term, kind, line)
    return replace(value, checks=value.checks + boundary_checks(value, mode, line))


def boundary_checks(term: Term, mode: str, line: int | None = None) -> tuple[Requirement, ...]:
    if width := boundary_width(term.sort, mode):
        return (fits(term.smt, width, line),)
    if term.sort in OPTIONALS and (width := boundary_width(OPTIONALS[term.sort], mode)):
        return under((fits(present(term).smt, width, line),), f"(not {is_none(term).smt})")
    if term.sort == BUFFER and (width := boundary_width(int, mode)):
        access = fits(f"(seq.nth {term.smt} idx)", width, line)
        return (
            Requirement(
                f"(forall ((idx Int)) (=> (and (<= 0 idx) (< idx (seq.len {term.smt}))) {access.formula}))",
                access.message,
                line,
            ),
        )
    return ()


def accepts_value(kind: Sort, mode: str, value: Value) -> bool:
    if not accepts(kind, value):
        return False
    if kind == BUFFER:
        return all(accepts_value(int, mode, item) for item in value)
    width = boundary_width(OPTIONALS.get(kind, kind), mode)
    return value is None or width is None or accepts(width, value)


def width_of(left: Sort, right: Sort) -> IntWidth:
    fixed = (sort for sort in (left, right) if isinstance(sort, IntWidth))
    return max(fixed, key=lambda item: item.value, default=IntWidth.I64)


def wrap(smt: str, width: IntWidth) -> str:
    return f"(- (mod (+ {smt} {-width.minimum}) {1 << width.value}) {-width.minimum})"


def negative(term: Term, mode: str, line: int, *, contract: bool = False) -> Term:
    if term.sort is float:
        return Term(float, f"(fp.neg {term.smt})", term.checks)
    require(term, int, line)
    width = width_of(term.sort, term.sort)
    raw = f"(- {term.smt})"
    if mode == "bv" and contract:
        return Term(term.sort, wrap(raw, width), term.checks)
    checks = (fits(raw, width, line),) if mode == "checked" and not contract else ()
    return Term(term.sort, raw, term.checks + checks)


def operate(
    operator: str, left: Term, right: Term, mode: str, line: int, *, contract: bool = False
) -> Term:
    if (left.sort is float or right.sort is float) and (
        operator in FLOAT_OPERATIONS or operator == "%"
    ):
        return float_operation(operator, left, right, line)
    if operator == "true_divide":
        return true_divide(left, right, line)
    if operator not in ARITHMETIC or (operator == "+" and left.sort in {str, bytes}):
        return binary(operator, left, right, line)
    return integer_operation(operator, left, right, mode, line, contract=contract)


def float_operation(operator: str, left: Term, right: Term, line: int) -> Term:
    left, right = as_float(left, line), as_float(right, line)
    checks = left.checks + right.checks
    if operator in {"/", "true_divide", "%"}:
        checks += (
            Requirement(f"(not (fp.isZero {right.smt}))", "Floating-point division by zero.", line),
        )
    if operator == "%":
        return Term(
            float,
            python_remainder(left.smt, right.smt),
            checks,
            nan_condition=remainder_nan(left.smt, right.smt),
        )
    return Term(float, f"({FLOAT_OPERATIONS[operator]} RNE {left.smt} {right.smt})", checks)


def as_float(value: Term, line: int) -> Term:
    if value.sort is float:
        return value
    require(value, int, line)
    converted = f"((_ to_fp 11 53) RNE (to_real {value.smt}))"
    check = Requirement(
        f"(not (fp.isInfinite {converted}))", "Integer conversion can overflow binary64.", line
    )
    return Term(float, converted, (*value.checks, check))


def true_divide(left: Term, right: Term, line: int) -> Term:
    require(left, int, line)
    require(right, int, line)
    lhs, rhs = left.smt, right.smt
    quotient = f"((_ to_fp 11 53) RNE (/ (to_real {lhs}) (to_real {rhs})))"
    result = f"(ite (and (= {lhs} 0) (< {rhs} 0)) (_ -zero 11 53) {quotient})"
    checks = (
        Requirement(f"(not (= {rhs} 0))", "Integer true division by zero.", line),
        Requirement(
            f"(not (fp.isInfinite {result}))", "Integer quotient can overflow binary64.", line
        ),
    )
    return Term(float, result, (*left.checks, *right.checks, *checks))


def integer_operation(
    operator: str, left: Term, right: Term, mode: str, line: int, *, contract: bool
) -> Term:
    require(left, int, line)
    require(right, int, line)
    width = width_of(left.sort, right.sort)
    sort = width if isinstance(left.sort, IntWidth) or isinstance(right.sort, IntWidth) else int
    checks = left.checks + right.checks
    bv = mode == "bv" and contract
    lhs, rhs = left.smt, right.smt
    if operator in BITWISE:
        if bv and operator in {"<<", ">>"}:
            rhs = wrap(rhs, width)
        if mode == "unbounded":
            name = unbounded_bitwise(operator, lhs, rhs)
            guards = (
                (Requirement(f"(<= 0 {rhs})", "Negative integer shift count.", line),)
                if operator in {"<<", ">>"}
                else ()
            )
        else:
            name, guards = bitwise(operator, lhs, rhs, width, line, bv)
        checks += guards
    elif operator in {"/", "//", "%"}:
        if bv:
            lhs, rhs = wrap(lhs, width), wrap(rhs, width)
        name, guards = divide(operator, lhs, rhs, width, mode, line, contract=contract)
        checks += guards
    else:
        name = f"({operator} {left.smt} {right.smt})"
    if bv and operator not in BITWISE:
        name = wrap(name, width)
    if mode == "checked" and not contract:
        checks += (fits(name, width, line),)
    return Term(sort, name, checks)


def divide(
    operator: str, left: str, right: str, width: IntWidth, mode: str, line: int, *, contract: bool
) -> tuple[str, tuple[Requirement, ...]]:
    # SMT-LIB uses Euclidean division. With a positive divisor it agrees with
    # Python's floor division. Negate both operands for a negative divisor.
    quotient = "(ite (> rhs 0) (div lhs rhs) (div (- lhs) (- rhs)))"
    result = quotient if operator != "%" else f"(- lhs (* rhs {quotient}))"
    checks = (Requirement(f"(not (= {right} 0))", "Integer division or remainder by zero.", line),)
    if mode == "checked" and not contract:
        checks += (
            Requirement(
                f"(not (and (= {left} (- {-width.minimum})) (= {right} (- 1))))",
                "Minimum signed integer divided by -1 can overflow.",
                line,
            ),
        )
    return f"(let ((lhs {left}) (rhs {right})) {result})", checks


def signed_bv(op: str, left: str, right: str, bits: int) -> str:
    return (
        f"(let ((word ({op} {left} {right}))) "
        f"(ite (= ((_ extract {bits - 1} {bits - 1}) word) #b0) (bv2int word) "
        f"(- (bv2int word) {1 << bits})))"
    )


def bitwise(
    operator: str, left: str, right: str, width: IntWidth, line: int, contract_bv: bool
) -> tuple[str, tuple[Requirement, ...]]:
    representation = width if contract_bv else IntWidth.I64
    bits = representation.value
    lhs = f"((_ int2bv {bits}) {left})"
    count = f"(ite (< {right} {bits}) {right} {bits})"
    shift = operator in {"<<", ">>"}
    rhs = f"((_ int2bv {bits}) {count if shift else right})"
    expression = signed_bv(BITWISE[operator], lhs, rhs, bits)
    checks = () if contract_bv else (fits(left, representation, line),)
    if shift:
        checks += (Requirement(f"(<= 0 {right})", "Negative integer shift count.", line),)
        if operator == "<<" and not contract_bv:
            checks += (
                Requirement(
                    f"(= (bvashr (bvshl {lhs} {rhs}) {rhs}) {lhs})",
                    f"Left shift can overflow the modeled signed {bits}-bit range.",
                    line,
                ),
            )
    elif not contract_bv:
        checks += (fits(right, representation, line),)
    return expression, checks
