"""IEEE-754 binary64 literals and operations shared by the proof and fixtures."""

import struct

FP64 = "(_ FloatingPoint 11 53)"
UNSIGNED_DECIMAL = r"(?:(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+)"
DECIMAL = "-?" + UNSIGNED_DECIMAL
COMPARE = {"<": "fp.lt", "<=": "fp.leq", ">": "fp.gt", ">=": "fp.geq"}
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
