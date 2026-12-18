"""Merge the two Explorer settings into a VS Code JSONC workspace file."""

import json
import re
from re import Match

NESTING_ENABLED = "explorer.fileNesting.enabled"
NESTING_PATTERNS = "explorer.fileNesting.patterns"
PARENT = "*.py.v.md"
CHILD = "${capture}.py"
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\r\n]*|/\*.*?\*/|\s+|[{}\[\]:,]|[^{}\[\]:,"/\s]+', re.S)


def with_file_nesting(text: str) -> str:
    if text.startswith("\ufeff"):
        return "\ufeff" + _merge_file_nesting(text[1:])
    return _merge_file_nesting(text)


def _merge_file_nesting(text: str) -> str:
    text = _set(text, NESTING_ENABLED, True)
    tokens = _tokens(text)
    fields, _ = _object(tokens, 0)
    patterns = fields.get(NESTING_PATTERNS)
    if patterns is None:
        return _set(text, NESTING_PATTERNS, {PARENT: CHILD})

    fields, _ = _object(tokens, patterns[0])
    current = fields.get(PARENT)
    if current is None:
        return _set(text, PARENT, CHILD, parent=NESTING_PATTERNS)
    value = json.loads(text[tokens[current[0]].start() : tokens[current[1] - 1].end()])
    if not isinstance(value, str):
        raise ValueError(f"VS Code file nesting pattern {PARENT!r} must be a string.")
    if CHILD in (pattern.strip() for pattern in value.split(",")):
        return text
    return _set(text, PARENT, f"{value}, {CHILD}" if value else CHILD, parent=NESTING_PATTERNS)


def _tokens(text: str) -> list[Match[str]]:
    tokens = []
    end = 0
    for token in TOKEN.finditer(text):
        if token.start() != end:
            raise ValueError("Invalid VS Code JSONC settings.")
        end = token.end()
        value = token.group()
        if not (value.isspace() or value.startswith(("//", "/*"))):
            tokens.append(token)
    values = [token.group() for token in tokens]
    if end != len(text) or not values or values[0] != "{":
        raise ValueError("VS Code settings must contain a JSONC object.")
    normalized = " ".join(
        value
        for index, value in enumerate(values)
        if not (value == "," and values[index + 1 : index + 2] in (["}"], ["]"]))
    )
    json.loads(normalized)
    return tokens


def _object(tokens: list[Match[str]], start: int) -> tuple[dict[str, tuple[int, int]], int]:
    if tokens[start].group() != "{":
        raise ValueError("VS Code file nesting patterns must contain an object.")
    fields = {}
    index = start + 1
    while tokens[index].group() != "}":
        key = json.loads(tokens[index].group())
        begin = index + 2
        index = _after_value(tokens, begin)
        fields[key] = (begin, index)
        if tokens[index].group() == ",":
            index += 1
    return fields, index


def _after_value(tokens: list[Match[str]], start: int) -> int:
    if tokens[start].group() not in ("{", "["):
        return start + 1
    depth = 0
    for index in range(start, len(tokens)):
        token = tokens[index].group()
        if token in ("{", "["):
            depth += 1
        if token in ("}", "]"):
            depth -= 1
            if depth == 0:
                return index + 1
    raise ValueError("Unclosed value in VS Code settings.")


def _set(text: str, key: str, value: object, *, parent: str | None = None) -> str:
    tokens = _tokens(text)
    fields, close = _object(tokens, 0)
    if parent is not None:
        fields, close = _object(tokens, fields[parent][0])
    encoded = json.dumps(value)
    existing = fields.get(key)
    if existing is not None:
        start = tokens[existing[0]].start()
        end = tokens[existing[1] - 1].end()
        return text[:start] + encoded + text[end:]

    last = tokens[close - 1]
    comma = "," if fields and last.group() != "," else ""
    position = tokens[close].start()
    indent = "  " if parent is None else "    "
    newline = "\r\n" if "\r\n" in text else "\n"
    entry = f"{newline}{indent}{json.dumps(key)}: {encoded}{newline}{indent[2:]}"
    trailing = text[last.end() : position]
    return text[: last.end()] + comma + trailing.rstrip() + entry + text[position:]
