"""Index exact Python buffers and encoded sequences with a bounds obligation."""

from .errors import VerificationError
from .logic import Term, require, sequence_call
from .safety import Requirement
from .sequences import UNIT_LENGTH
from .value_types import BUFFER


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
