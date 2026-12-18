"""Decode the solver's get-value responses into portable report witnesses."""

import re

from .errors import VerificationError
from .floating import float_model
from .logic import option_suffix
from .records import Enumeration, Records, VariantUnion
from .sequences import ALPHABET, decode
from .value_types import BUFFER, EnumValue, NamedType, RecordValue, Sort, payload_type

TOKEN = re.compile(r'"(?:[^"]|"")*"|[()]|[^()\s]+')


def expressions(text: str) -> list:
    root = []
    stack = [root]
    for token in TOKEN.findall(text):
        if token == "(":
            current = []
            stack[-1].append(current)
            stack.append(current)
        elif token == ")":
            if len(stack) == 1:
                raise ValueError
            stack.pop()
        else:
            stack[-1].append(token)
    if len(stack) != 1:
        raise ValueError
    return root


def read_values(output: str, symbols: set[str]) -> dict:
    try:
        status, values = expressions(output)
        pairs = dict(values)
        if status != "sat" or pairs.keys() != symbols:
            raise ValueError
    except (ValueError, TypeError) as error:
        raise VerificationError("Could not decode the Z3 counterexample.", stage="tool") from error
    return pairs


def decode_value(raw, kind: Sort, records: Records):
    if (payload := payload_type(kind)) is not None:
        if raw == f"none_{option_suffix(kind)}":
            return None
        _, raw = raw
        kind = payload
    if isinstance(kind, NamedType):
        return decode_named(raw, records[kind], records)
    if kind in ALPHABET:
        value = decode(raw, kind)
        return bytes(value) if kind is bytes else value
    if kind is float:
        return float_model(raw)
    if kind == BUFFER:
        return decode_buffer(raw, records)
    if kind is bool:
        if raw not in ("true", "false"):
            raise ValueError
        return raw == "true"
    return decode_integer(raw)


def decode_integer(raw) -> int:
    if isinstance(raw, list):
        operator, number = raw
        if operator != "-":
            raise ValueError
        return -int(number)
    return int(raw)


def decode_buffer(raw, records: Records) -> list[int]:
    head, *parts = raw
    if head == "seq.unit":
        [item] = parts
        return [decode_value(item, int, records)]
    if head == "seq.++":
        return [item for part in parts for item in decode_buffer(part, records)]
    if head == "as" and parts[0] == "seq.empty":
        return []
    raise ValueError


def decode_named(raw, record, records: Records):
    constructor, *values = raw if isinstance(raw, list) else [raw]
    if isinstance(record, Enumeration):
        member = next(member for member in record.members if record.symbol(member) == constructor)
        return EnumValue(record.kind, member)
    if isinstance(record, VariantUnion):
        variant = next(
            variant for variant in record.variants if record.symbol(variant.name) == constructor
        )
        [payload] = values
        return decode_value(payload, variant, records)
    if constructor != record.constructor:
        raise ValueError
    return RecordValue(
        record.kind,
        tuple(
            (field, decode_value(value, field_kind, records))
            for (field, field_kind), value in zip(record.fields.items(), values, strict=True)
        ),
    )
