"""Injective SMT encodings for Python Unicode strings and byte sequences."""

HEX = '(re.union (re.range "0" "9") (re.range "a" "f"))'
TEXT_UNIT = f'(re.union (re.++ (str.to_re "0") {" ".join([HEX] * 5)}) (re.++ (str.to_re "10") {" ".join([HEX] * 4)}))'
ALPHABET = {str: f"(re.* {TEXT_UNIT})", bytes: f"(re.* (re.++ {HEX} {HEX}))"}
UNIT_LENGTH = {str: 6, bytes: 2}
PREDICATES = {"starts_with", "ends_with", "contains", "is_empty", "is_ascii"}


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
    if operator == "is_ascii":
        prefix = "0000" if kind is str else ""
        unit = f'(re.++ (str.to_re "{prefix}") (re.range "0" "7") {HEX})'
        return f"(str.in_re {left} (re.* {unit}))"
    right = values[1]
    if operator == "starts_with":
        return f"(str.prefixof {right} {left})"
    if operator == "ends_with":
        return f"(str.suffixof {right} {left})"
    alphabet = ALPHABET[kind]
    return f"(str.in_re {left} (re.++ {alphabet} (str.to_re {right}) {alphabet}))"
