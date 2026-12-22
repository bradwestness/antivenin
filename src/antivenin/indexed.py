"""Index exact Python buffers and encoded sequences with a bounds obligation."""

import re

from .errors import VerificationError
from .logic import Term, require, sequence_call
from .safety import Requirement
from .sequences import UNIT_LENGTH
from .value_types import BUFFER

INTEGER_LITERAL = re.compile(r"(?:[0-9]+|\(- [0-9]+\))")
MAX_UNROLLED_COUNT = 64

COUNT_RANGE_SMT = """
(define-fun-rec count_range_raw ((lo Int) (hi Int) (pred (Array Int Bool))) Int
  (ite (<= hi lo) 0
    (+ (ite (select pred lo) 1 0) (count_range_raw (+ lo 1) hi pred))))
(define-fun count_range ((lo Int) (hi Int) (pred (Array Int Bool))) Int
  (let ((raw (count_range_raw lo hi pred))
        (span (ite (< lo hi) (- hi lo) 0)))
    (ite (< raw 0) 0 (ite (> raw span) span raw))))
"""

COUNT_SEQ_INT_SMT = """
(define-fun-rec count_seq_int ((s (Seq Int)) (lo Int) (hi Int) (v Int)) Int
  (ite (<= hi lo) 0
    (+ (ite (= (seq.nth s lo) v) 1 0) (count_seq_int s (+ lo 1) hi v))))
"""

COUNT_STR_UNIT_SMT = """
(define-fun-rec count_str_unit ((s String) (w Int) (lo Int) (hi Int) (v String)) Int
  (ite (<= hi lo) 0
    (+ (ite (= (str.substr s (* w lo) w) v) 1 0) (count_str_unit s w (+ lo 1) hi v))))
"""


def collection_definitions(script: str) -> str:
    parts = []
    if "count_range" in script:
        parts.append(COUNT_RANGE_SMT)
    if "count_seq_int" in script:
        parts.append(COUNT_SEQ_INT_SMT)
    if "count_str_unit" in script:
        parts.append(COUNT_STR_UNIT_SMT)
    return "".join(parts)


def const_int(smt: str) -> int | None:
    if not INTEGER_LITERAL.fullmatch(smt):
        return None
    return int(smt) if smt.isdecimal() else -int(smt[3:-1])


def indexed(target: Term, index: Term, line: int, *, native: bool = False) -> Term:
    require(index, int, line)
    if target.sort not in {BUFFER, bytes, str}:
        raise VerificationError("Indexed access requires a buffer, bytes, or text.", line=line)
    length = sequence_call("len", [target], line).smt
    at = index.smt
    if native:
        at = f"(ite (< {at} 0) (+ {length} {at}) {at})"
    check = Requirement(f"(and (<= 0 {at}) (< {at} {length}))", "Index can be out of bounds.", line)
    sort, value = item_at(target, at)
    return Term(sort, value, (*target.checks, *index.checks, check))


def item_at(target: Term, at: str):
    if target.sort == BUFFER:
        return int, f"(seq.nth {target.smt} {at})"
    width = UNIT_LENGTH[target.sort]
    substring = f"(str.substr {target.smt} (* {width} {at}) {width})"
    if target.sort is str:
        return str, substring
    # In-bounds nibbles are hex digits. The modulo encodes their range directly for Z3.
    high = '(mod (str.indexof "0123456789abcdef" (str.at byte 0) 0) 16)'
    low = '(mod (str.indexof "0123456789abcdef" (str.at byte 1) 0) 16)'
    return int, f"(let ((byte {substring})) (+ (* 16 {high}) {low}))"


def quantifier_term(
    kind: str, symbol: str, lower: Term, upper: Term, body: Term, line: int
) -> Term:
    lower, upper = (require(bound, int, line) for bound in (lower, upper))
    body = require(body, bool, line)
    domain = f"(and (<= {lower.smt} {symbol}) (< {symbol} {upper.smt}))"
    quantify_all = f"(forall (({symbol} Int)) (=> {domain} "
    safety = tuple(
        Requirement(quantify_all + check.formula + "))", check.message, check.line)
        for check in body.checks
    )
    checks = lower.checks + upper.checks + safety
    if kind == "forall":
        return Term(bool, quantify_all + body.smt + "))", checks)
    if kind == "exists":
        return Term(bool, f"(exists (({symbol} Int)) (and {domain} {body.smt}))", checks)
    return _count_term(symbol, lower, upper, body, checks)


def _count_term(
    symbol: str, lower: Term, upper: Term, body: Term, checks: tuple[Requirement, ...]
) -> Term:
    lo_val, hi_val = const_int(lower.smt), const_int(upper.smt)
    if lo_val is not None and hi_val is not None:
        if hi_val <= lo_val:
            return Term(int, "0", checks)
        if hi_val - lo_val <= MAX_UNROLLED_COUNT:
            pieces = [
                f"(let (({symbol} {n if n >= 0 else f'(- {-n})'})) (ite {body.smt} 1 0))"
                for n in range(lo_val, hi_val)
            ]
            expr = pieces[0] if len(pieces) == 1 else f"(+ {' '.join(pieces)})"
            return Term(int, expr, checks)
    return Term(
        int, f"(count_range {lower.smt} {upper.smt} (lambda (({symbol} Int)) {body.smt}))", checks
    )


def permutation_term(left: Term, right: Term, cursor: int, line: int) -> Term:
    if left.sort not in {BUFFER, bytes, str} or right.sort != left.sort:
        raise VerificationError(
            "permutation requires two indexed collections of the same type.", line=line
        )
    checks = left.checks + right.checks
    val = f"permv{cursor}"
    if left.sort == BUFFER:
        smt = (
            f"(and (= (seq.len {left.smt}) (seq.len {right.smt})) "
            f"(forall (({val} Int)) (= (count_seq_int {left.smt} 0 (seq.len {left.smt}) {val}) "
            f"(count_seq_int {right.smt} 0 (seq.len {right.smt}) {val}))))"
        )
        return Term(bool, smt, checks)
    width = UNIT_LENGTH[left.sort]
    llen = f"(div (str.len {left.smt}) {width})"
    rlen = f"(div (str.len {right.smt}) {width})"
    smt = (
        f"(and (= (str.len {left.smt}) (str.len {right.smt})) "
        f"(forall (({val} String)) (= (count_str_unit {left.smt} {width} 0 {llen} {val}) "
        f"(count_str_unit {right.smt} {width} 0 {rlen} {val}))))"
    )
    return Term(bool, smt, checks)
