"""Turn Markdown rows into Python calls through their declared signatures."""

import re
from dataclasses import dataclass
from inspect import Parameter
from types import CodeType

from .document import FunctionSpec
from .errors import VerificationError

INTEGER = re.compile(r"-?(?:0[xX][0-9a-fA-F]+(?:_[0-9a-fA-F]+)*|[0-9]+(?:_[0-9]+|,[0-9]{3})*)")


@dataclass(frozen=True)
class Example:
    function: str
    line: int
    args: tuple[int | bool, ...]
    kwargs: dict[str, int | bool]
    inputs: dict[str, int | bool]
    expected: int | bool

    @property
    def id(self) -> str:
        return f"{self.function}[line {self.line}]"


def cell(text: str, kind: type, line: int) -> int | bool:
    text = text.strip().removeprefix("`").removesuffix("`").strip()
    if kind is bool and text in {"true", "false"}:
        return text == "true"
    if kind is int and INTEGER.fullmatch(text):
        base = 16 if text.lstrip("-").lower().startswith("0x") else 10
        try:
            return int(text.replace(",", "").replace("_", ""), base)
        except ValueError as error:
            raise VerificationError(
                "Example integer literal is too large.", stage="parse", line=line
            ) from error
    raise VerificationError(
        f"Expected a {kind.__name__} example cell, got {text!r}.", stage="parse", line=line
    )


def examples_for(spec: FunctionSpec) -> list[Example]:
    table = spec.function.examples
    if table is None:
        return []
    columns = [header.strip().strip("`") for header in table.headers]
    expected = ["returns", *spec.signature.parameters]
    if sorted(columns) != sorted(expected):
        raise VerificationError(
            f"Example headers must name exactly {', '.join(expected)}.",
            stage="parse",
            line=spec.example_lines[0] - 2,
        )
    return [
        make_example(spec, dict(zip(columns, row, strict=True)), line)
        for line, row in zip(spec.example_lines, table.rows, strict=True)
    ]


def make_example(spec: FunctionSpec, cells: dict[str, str], line: int) -> Example:
    args = []
    kwargs = {}
    omitted_positional = False
    for param in spec.signature.parameters.values():
        raw = cells[param.name]
        if not raw:
            if param.default is Parameter.empty:
                raise VerificationError(
                    f"Missing required input {param.name!r}.", stage="parse", line=line
                )
            omitted_positional |= param.kind is Parameter.POSITIONAL_ONLY
            continue
        value = cell(raw, param.annotation, line)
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
    expected = cell(cells["returns"], spec.signature.return_annotation, line)
    return Example(spec.function.name, line, tuple(args), kwargs, dict(bound.arguments), expected)


def namespace_for(code: CodeType) -> dict:
    namespace: dict = {"__builtins__": {}, "int": int, "bool": bool}
    exec(code, namespace)
    return namespace


def example_value(namespace: dict, example: Example) -> int | bool:
    return namespace[example.function](*example.args, **example.kwargs)


def matches_example(actual: int | bool, example: Example) -> bool:
    return type(actual) is type(example.expected) and actual == example.expected
