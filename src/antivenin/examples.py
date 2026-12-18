"""Turn Markdown rows into Python calls through their declared signatures."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from inspect import Parameter
from pathlib import Path
from types import CodeType, NoneType

from verifiedmark.syntax import is_safe_relative_path

from .document import FunctionSpec
from .errors import VerificationError
from .string_literals import STRING, STRING_TOKEN, decode_string
from .value_types import OPTIONALS, SCALARS, Sort, Value, accepts, annotation_name

INTEGER = re.compile(r"-?(?:0[xX][0-9a-fA-F]+(?:_[0-9a-fA-F]+)*|[0-9]+(?:_[0-9]+|,[0-9]{3})*)")

FILE = re.compile(r"@file\((" + STRING_TOKEN + r")\)")


@dataclass(frozen=True)
class Example:
    function: str
    line: int
    args: tuple[Value, ...]
    kwargs: dict[str, Value]
    inputs: dict[str, Value]
    expected: Value

    @property
    def id(self) -> str:
        return f"{self.function}[line {self.line}]"


@dataclass(frozen=True)
class FixtureData:
    spec_path: Path
    constants: dict[str, Value]

    def cell(self, text: str, kind: Sort, line: int) -> Value:
        text = text.strip().removeprefix("`").removesuffix("`").strip()
        if text in self.constants and accepts(kind, self.constants[text]):
            return self.constants[text]
        if match := FILE.fullmatch(text):
            return self.file(match[1], kind, line)
        return literal_cell(text, kind, line)

    def file(self, ref: str, kind: Sort, line: int) -> str | bytes:
        file = decode_string(ref, line)
        if type(file) is not str or not is_safe_relative_path(file):
            raise VerificationError("Unsafe file fixture path.", stage="parse", line=line)
        directory = self.spec_path.parent.resolve()
        path = (directory / file.replace("\\", "/")).resolve()
        if not path.is_relative_to(directory) or not path.is_file():
            raise VerificationError("Missing or unsafe file fixture.", stage="parse", line=line)
        try:
            if kind is bytes:
                return path.read_bytes()
            if kind is str:
                return path.read_bytes().decode("utf-8")
        except (OSError, UnicodeError) as error:
            raise VerificationError(
                "Could not read the typed file fixture.", stage="parse", line=line
            ) from error
        raise VerificationError(
            "A file fixture requires a str or bytes type.", stage="parse", line=line
        )


def literal_cell(text: str, kind: Sort, line: int) -> Value:
    if text == "None" and (kind is NoneType or kind in OPTIONALS):
        return None
    scalar = OPTIONALS.get(kind, kind)
    if scalar is bool and text in {"true", "false"}:
        return text == "true"
    if scalar in {str, bytes} and STRING.fullmatch(text):
        value = decode_string(text, line)
        if type(value) is scalar:
            return value
        if scalar is bytes:
            return value.encode()
    if scalar is int and INTEGER.fullmatch(text):
        base = 16 if text.lstrip("-").lower().startswith("0x") else 10
        try:
            return int(text.replace(",", "").replace("_", ""), base)
        except ValueError as error:
            raise VerificationError(
                "Example integer literal is too large.", stage="parse", line=line
            ) from error
    raise VerificationError(
        f"Expected a {annotation_name(kind)} example cell, got {text!r}.", stage="parse", line=line
    )


def examples_for(spec: FunctionSpec, data: FixtureData) -> list[Example]:
    cases = [
        make_example(spec, case.bindings, line, data)
        for case, line in zip(spec.function.cases, spec.case_lines, strict=True)
    ]
    table = spec.function.examples
    if table is None:
        return cases
    columns = [header.strip().strip("`") for header in table.headers]
    expected = ["returns", *spec.signature.parameters]
    if sorted(columns) != sorted(expected):
        raise VerificationError(
            f"Example headers must name exactly {', '.join(expected)}.",
            stage="parse",
            line=spec.example_lines[0] - 2,
        )
    rows = [
        make_example(spec, dict(zip(columns, row, strict=True)), line, data)
        for line, row in zip(spec.example_lines, table.rows, strict=True)
    ]
    return sorted(rows + cases, key=lambda example: example.line)


def make_example(
    spec: FunctionSpec, cells: dict[str, str], line: int, data: FixtureData
) -> Example:
    if extra := cells.keys() - {"returns", *spec.signature.parameters}:
        raise VerificationError(
            f"Unknown example bindings {sorted(extra)}.", stage="parse", line=line
        )
    args = []
    kwargs = {}
    omitted_positional = False
    for param in spec.signature.parameters.values():
        raw = cells.get(param.name, "")
        if not raw:
            if param.default is Parameter.empty:
                raise VerificationError(
                    f"Missing required input {param.name!r}.", stage="parse", line=line
                )
            omitted_positional |= param.kind is Parameter.POSITIONAL_ONLY
            continue
        value = data.cell(raw, param.annotation, line)
        if param.kind is Parameter.POSITIONAL_ONLY:
            if omitted_positional:
                raise VerificationError(
                    "Cannot supply a positional-only value after omitting an earlier one.",
                    stage="parse",
                    line=line,
                )
            args.append(value)
        else:
            kwargs[param.name] = value
    bound = spec.signature.bind(*args, **kwargs)
    bound.apply_defaults()
    returns = spec.signature.return_annotation
    expected = data.cell(cells.get("returns", "None" if returns is NoneType else ""), returns, line)
    return Example(spec.function.name, line, tuple(args), kwargs, dict(bound.arguments), expected)


def namespace_for(code: CodeType) -> dict:
    namespace: dict = {"__builtins__": {}, **SCALARS, "Callable": Callable, "len": len}
    exec(code, namespace)
    return namespace


def example_value(namespace: dict, example: Example) -> Value:
    return namespace[example.function](*example.args, **example.kwargs)


def matches_example(actual: Value, example: Example) -> bool:
    return type(actual) is type(example.expected) and actual == example.expected
