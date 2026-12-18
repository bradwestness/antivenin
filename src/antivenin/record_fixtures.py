"""Read portable field and positional record values in acceptance fixtures."""

import re
from collections.abc import Callable

from .errors import VerificationError
from .records import Record
from .string_literals import STRING_TOKEN
from .value_types import RecordValue, Sort, Value

HEAD = re.compile(r"(?:(?P<name>[A-Za-z_][A-Za-z_0-9]*)\s*)?(?P<opening>[({])")
DELIMITER = re.compile(STRING_TOKEN + r"|[()\[\]{},]")
CLOSERS = {"(": ")", "[": "]", "{": "}"}


def read_record(
    text: str, record: Record, cell: Callable[[str, Sort], Value], line: int
) -> RecordValue:
    match = HEAD.match(text)
    try:
        if match is None or match["name"] not in {None, record.kind.name}:
            raise ValueError
        opening = match["opening"]
        if not text.endswith(CLOSERS[opening]):
            raise ValueError
        items = comma_parts(text[match.end() : -1])
        bindings = (
            dict(zip(record.fields, items, strict=True)) if opening == "(" else named_fields(items)
        )
        if bindings.keys() != record.fields.keys():
            raise ValueError
    except ValueError as error:
        raise VerificationError(
            f"Expected fields {list(record.fields)} of {record.kind.name} in a record fixture.",
            stage="parse",
            line=line,
        ) from error
    return RecordValue(
        record.kind,
        tuple((name, cell(bindings[name], kind)) for name, kind in record.fields.items()),
    )


def named_fields(items: list[str]) -> dict[str, str]:
    fields = {}
    for item in items:
        name, delimiter, text = item.partition(":")
        name = name.strip()
        if not delimiter or name in fields:
            raise ValueError
        fields[name] = text.strip()
    return fields


def comma_parts(text: str) -> list[str]:
    parts, stack = [], []
    start = 0
    for match in DELIMITER.finditer(text):
        token = match[0]
        if token in CLOSERS:
            stack.append(CLOSERS[token])
        elif token in CLOSERS.values():
            if not stack or stack.pop() != token:
                raise ValueError
        elif token == "," and not stack:
            parts.append(text[start : match.start()].strip())
            start = match.end()
    if stack:
        raise ValueError
    if tail := text[start:].strip():
        parts.append(tail)
    return parts
