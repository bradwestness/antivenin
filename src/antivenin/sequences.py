"""Injective SMT encodings for Python Unicode strings and byte sequences."""

from functools import cache

HEX = '(re.union (re.range "0" "9") (re.range "a" "f"))'
TEXT_UNIT = f'(re.union (re.++ (str.to_re "0") {" ".join([HEX] * 5)}) (re.++ (str.to_re "10") {" ".join([HEX] * 4)}))'
ALPHABET = {str: f"(re.* {TEXT_UNIT})", bytes: f"(re.* (re.++ {HEX} {HEX}))"}
UNIT_LENGTH = {str: 6, bytes: 2}
UNARY = {"is_empty", "is_ascii", "is_ascii_printable", "is_ascii_alphanumeric", "has_control_chars"}
PREDICATES = {"starts_with", "ends_with", "contains", *UNARY}


def smt_literal(value: str | bytes) -> str:
    encoded = (
        value.hex() if isinstance(value, bytes) else "".join(f"{ord(char):06x}" for char in value)
    )
    return f'"{encoded}"'


def decode(smt: str, kind: type[str] | type[bytes]) -> list[int] | str:
    raw = smt[1:-1]
    if kind is bytes:
        return list(bytes.fromhex(raw))
    return "".join(chr(int(raw[index : index + 6], 16)) for index in range(0, len(raw), 6))


def predicate_smt(operator: str, kind: type, values: list[str]) -> str:
    left = values[0]
    if operator == "is_empty":
        return f'(= {left} "")'
    if operator in UNARY:
        return ascii_predicate(operator, kind, left)
    right = values[1]
    if operator == "starts_with":
        return f"(str.prefixof {right} {left})"
    if operator == "ends_with":
        return f"(str.suffixof {right} {left})"
    alphabet = ALPHABET[kind]
    return f"(str.in_re {left} (re.++ {alphabet} (str.to_re {right}) {alphabet}))"


def ascii_predicate(operator: str, kind: type, left: str) -> str:
    prefix = "0000" if kind is str else ""
    units = {
        "is_ascii": f'(re.++ (re.range "0" "7") {HEX})',
        "is_ascii_printable": f'(re.union (re.++ (re.range "2" "6") {HEX}) (re.++ (str.to_re "7") (re.union (re.range "0" "9") (re.range "a" "e"))))',
        "is_ascii_alphanumeric": (
            '(re.union (re.++ (str.to_re "3") (re.range "0" "9")) '
            '(re.++ (re.union (str.to_re "4") (str.to_re "6")) (re.union (re.range "1" "9") (re.range "a" "f"))) '
            '(re.++ (re.union (str.to_re "5") (str.to_re "7")) (re.union (re.range "0" "9") (str.to_re "a"))))'
        ),
        "has_control_chars": f'(re.union (re.++ (re.range "0" "1") {HEX}) (str.to_re "7f"))',
    }
    unit = f'(re.++ (str.to_re "{prefix}") {units[operator]})'
    if operator == "has_control_chars":
        return f"(str.in_re {left} (re.++ {ALPHABET[kind]} {unit} {ALPHABET[kind]}))"
    membership = f"(str.in_re {left} (re.* {unit}))"
    if operator == "is_ascii_alphanumeric":
        return f"(and {membership} {ascii_predicate('is_ascii_printable', kind, left)})"
    if operator == "is_ascii_printable":
        safe = ascii_predicate("is_ascii", kind, left)
        controls = ascii_predicate("has_control_chars", kind, left)
        return f"(and {membership} {safe} (not {controls}))"
    return membership


@cache
def space_units() -> str:
    units = [
        f"(str.to_re {smt_literal(chr(codepoint))})"
        for codepoint in range(0x110000)
        if chr(codepoint).isspace()
    ]
    return "(re.union " + " ".join(units) + ")"


def path_predicate(path: str) -> str:
    prefix_pattern = f"(re.union {space_units()} (str.to_re {smt_literal('/')}) (str.to_re {smt_literal(chr(92))}))"
    text = ALPHABET[str]
    controls = f'(re.++ (str.to_re "0000") (re.range "0" "1") {HEX})'
    contains = [
        predicate_smt("contains", str, [path, smt_literal(fragment)]) for fragment in (":", "..")
    ]
    invalid = [
        f'(= {path} "")',
        f"(str.in_re {path} (re.++ {prefix_pattern} {text}))",
        f"(str.in_re {path} (re.++ {text} {space_units()}))",
        f"(str.in_re {path} (re.++ {text} {controls} {text}))",
        *contains,
    ]
    return "(not (or " + " ".join(invalid) + "))"
