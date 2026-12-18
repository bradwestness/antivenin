"""Decode Core's text and byte escapes without Python code evaluation."""

import re

from .errors import VerificationError

STRING_TOKEN = r"""b?(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')"""
STRING = re.compile(STRING_TOKEN)
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", '"': '"', "'": "'", "\\": "\\", "|": "|"}
HEX_ESCAPE = re.compile(r"[0-9a-fA-F]+")


def decode_string(token: str, line: int) -> str | bytes:
    binary = token.startswith("b")
    source = token[2:-1] if binary else token[1:-1]
    parts = []
    cursor = 0
    try:
        while cursor < len(source):
            if source[cursor] != "\\":
                parts.append(source[cursor])
                cursor += 1
                continue
            escape = source[cursor + 1]
            cursor += 2
            if escape in ESCAPES:
                parts.append(ESCAPES[escape])
                continue
            length = {"x": 2, "u": 4}[escape]
            hex_value = source[cursor : cursor + length]
            if len(hex_value) != length or not HEX_ESCAPE.fullmatch(hex_value):
                raise ValueError
            parts.append(chr(int(hex_value, 16)))
            cursor += length
        text = "".join(parts)
        return text.encode("latin-1") if binary else text
    except (IndexError, KeyError, ValueError) as error:
        raise VerificationError(
            "Invalid Core string or byte escape.", stage="parse", line=line
        ) from error
