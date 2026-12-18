"""Lower bounded calls to Python's integer byte decoder."""

import ast
from collections.abc import Callable
from inspect import Parameter, Signature

from .arithmetic import boundary_checks
from .errors import VerificationError
from .indexed import item_at
from .logic import Term, require, sequence_call
from .safety import Requirement
from .signature import scalar_literal

MAX_DECODE_BYTES = 8
FROM_BYTES = Signature(
    [
        Parameter("bytes", Parameter.POSITIONAL_OR_KEYWORD),
        Parameter("byteorder", Parameter.POSITIONAL_OR_KEYWORD),
        Parameter("signed", Parameter.KEYWORD_ONLY),
    ]
)


def lower_from_bytes(node: ast.Call, evaluate: Callable[[ast.expr], Term], overflow: str) -> Term:
    if any(isinstance(arg, ast.Starred) for arg in node.args) or any(
        keyword.arg is None for keyword in node.keywords
    ):
        raise VerificationError("int.from_bytes requires explicit arguments.", line=node.lineno)
    keywords = {keyword.arg: keyword.value for keyword in node.keywords}
    keywords.setdefault("signed", ast.Constant(value=False, lineno=node.lineno))
    try:
        bound = FROM_BYTES.bind(*node.args, **keywords)
    except TypeError as error:
        raise VerificationError(
            f"Invalid int.from_bytes call: {error}", line=node.lineno
        ) from error

    payload = require(evaluate(bound.arguments["bytes"]), bytes, node.lineno)
    order = scalar_literal(bound.arguments["byteorder"])
    signed = scalar_literal(bound.arguments["signed"])
    if order not in ("big", "little") or type(signed) is not bool:
        raise VerificationError(
            "int.from_bytes requires a literal byte order and signedness.", line=node.lineno
        )
    length = sequence_call("len", [payload], node.lineno)
    fits = Requirement(
        f"(<= {length.smt} {MAX_DECODE_BYTES})",
        f"int.from_bytes can exceed the {MAX_DECODE_BYTES}-byte proof bound.",
        node.lineno,
    )
    terms = [
        _octet(payload, length.smt, exponent, big_endian=order == "big", signed=signed)
        for exponent in range(MAX_DECODE_BYTES)
    ]
    decoded = Term(int, f"(+ {' '.join(terms)})", (*length.checks, fits))
    return Term(
        decoded.sort,
        decoded.smt,
        (*decoded.checks, *boundary_checks(decoded, overflow, node.lineno)),
    )


def _octet(payload: Term, length: str, exponent: int, *, big_endian: bool, signed: bool) -> str:
    index = f"(- {length} {exponent + 1})" if big_endian else str(exponent)
    _, value = item_at(payload, index)
    if signed:
        sign = f"(and (= {length} {exponent + 1}) (<= 128 octet))"
        value = f"(let ((octet {value})) (ite {sign} (- octet 256) octet))"
    return f"(ite (< {exponent} {length}) (* {256**exponent} {value}) 0)"
