"""IEEE-754 binary64 literals and operations shared by the proof and fixtures."""

import struct

FP64 = "(_ FloatingPoint 11 53)"
UNSIGNED_DECIMAL = r"(?:(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+)"
DECIMAL = "-?" + UNSIGNED_DECIMAL
COMPARE = {"<": "fp.lt", "<=": "fp.leq", ">": "fp.gt", ">=": "fp.geq", "=": "fp.eq"}
ARITHMETIC = {"+": "fp.add", "-": "fp.sub", "*": "fp.mul", "/": "fp.div", "true_divide": "fp.div"}


def smt_float(value: float) -> str:
    return f"((_ to_fp 11 53) #x{struct.pack('>d', value).hex()})"


def float_model(raw) -> float:
    if len(raw) == 4 and raw[0] == "fp":
        sign, exponent, fraction = (int(part[2:], 16 if part[1] == "x" else 2) for part in raw[1:])
        bits = (sign << 63) | (exponent << 52) | fraction
        return struct.unpack(">d", bits.to_bytes(8, "big"))[0]
    if len(raw) == 4 and raw[0] == "_" and raw[2:] == ["11", "53"]:
        special = {
            "NaN": float("nan"),
            "+oo": float("inf"),
            "-oo": float("-inf"),
            "+zero": 0.0,
            "-zero": -0.0,
        }
        return special[raw[1]]
    raise ValueError


def mixed_compare(operator: str, left: str, right: str, *, float_left: bool) -> str:
    floating, integer = (left, right) if float_left else (right, left)
    op = (
        operator if float_left else {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "=": "="}[operator]
    )
    finite = f"({op} (fp.to_real {floating}) (to_real {integer}))"
    infinite = {
        "<": f"(fp.isNegative {floating})",
        "<=": f"(fp.isNegative {floating})",
        ">": f"(fp.isPositive {floating})",
        ">=": f"(fp.isPositive {floating})",
        "=": "false",
    }[op]
    return f"(and (not (fp.isNaN {floating})) (ite (fp.isInfinite {floating}) {infinite} {finite}))"


def remainder_nan(left: str, right: str) -> str:
    # A finite dividend and nonzero, non-NaN divisor never yield NaN.
    # With an infinite divisor the native remainder uses the dividend or
    # the divisor, while a finite divisor can never sum opposite infinities.
    return f"(or (fp.isNaN {left}) (fp.isNaN {right}) (fp.isInfinite {left}) (fp.isZero {right}))"


def python_remainder(left: str, right: str) -> str:
    # Python uses fmod (quotient truncated towards zero), then adjusts a
    # nonzero remainder to the divisor's sign. IEEE fp.rem rounds the quotient
    # to nearest, so it cannot be used here.
    return (
        f"(let ((x {left}) (y {right})) "
        "(let ((q (/ (fp.to_real x) (fp.to_real y)))) "
        "(let ((truncated (ite (< q 0) (- (to_int (- q))) (to_int q)))) "
        "(let ((ordinary ((_ to_fp 11 53) RNE "
        "(- (fp.to_real x) (* (to_real truncated) (fp.to_real y)))))) "
        "(let ((r (ite (fp.isInfinite y) x ordinary))) "
        "(ite (or (fp.isNaN x) (fp.isNaN y) (fp.isInfinite x) (fp.isZero y)) (_ NaN 11 53) "
        "(ite (fp.isZero r) (ite (fp.isNegative y) (_ -zero 11 53) (_ +zero 11 53)) "
        "(ite (= (fp.isNegative r) (fp.isNegative y)) r (fp.add RNE r y)))))))))"
    )
