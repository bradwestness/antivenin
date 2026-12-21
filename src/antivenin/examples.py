"""Turn Markdown rows into Python calls through their declared signatures."""

import random
import re
import sys
from builtins import __build_class__
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from inspect import Parameter, Signature
from pathlib import Path
from types import CodeType, ModuleType, NoneType
from typing import Annotated
from uuid import uuid4

from verifiedmark.syntax import is_safe_relative_path

from .arithmetic import accepts_value
from .document import FunctionSpec
from .errors import VerificationError
from .floating import DECIMAL
from .record_fixtures import comma_parts, read_record
from .records import Enumeration, Record, Records, VariantUnion, as_python, from_python
from .signature import ports_for
from .string_literals import STRING, STRING_TOKEN, decode_string
from .value_types import (
    BUFFER,
    INTEGERS,
    OPTIONALS,
    SCALARS,
    EnumValue,
    OptionalType,
    Port,
    Sort,
    Value,
    accepts,
    annotation_name,
)
from .virtual_host import VirtualHost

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
    records: Records = field(default_factory=dict, repr=False)
    ports: dict[str, Port] = field(default_factory=dict, repr=False)
    seed: int = 0
    stdin: bytes | None = None
    stdout: bytes | None = None
    stderr: bytes | None = None

    @property
    def id(self) -> str:
        return f"{self.function}[line {self.line}]"


@dataclass(frozen=True)
class ExampleOutcome:
    value: Value
    stdout: bytes
    stderr: bytes = b""


class FencedCell(str):
    """The literal text content of a Case fence."""

    def decode(self, kind: Sort, line: int) -> str | bytes:
        scalar = OPTIONALS.get(kind, kind)
        if scalar is str:
            return str(self)
        if scalar is bytes:
            return self.encode("utf-8")
        raise VerificationError(
            "A fenced Case value requires str or bytes.", stage="parse", line=line
        )


@dataclass(frozen=True)
class FixtureData:
    spec_path: Path
    constants: dict[str, Value]
    records: Records = field(default_factory=dict)

    def cell(self, text: str, kind: Sort, line: int, overflow: str = "unbounded") -> Value:
        if isinstance(text, FencedCell):
            return text.decode(kind, line)
        text = text.strip().removeprefix("`").removesuffix("`").strip()
        if text in self.constants and accepts(kind, self.constants[text]):
            return self.constants[text]
        if isinstance(kind, OptionalType):
            return None if text == "None" else self.cell(text, kind.payload, line, overflow)
        if isinstance(definition := self.records.get(kind), Enumeration):
            definition.member(text, line)
            return EnumValue(kind, text)
        if isinstance(definition, VariantUnion):
            variant_name = text.partition("(")[0].partition("{")[0].strip()
            kind = next(
                (variant for variant in definition.variants if variant.name == variant_name), kind
            )
            if kind == definition.kind:
                raise VerificationError(
                    f"Unknown {definition.kind.name} variant.", stage="parse", line=line
                )
            definition = self.records[kind]
        if isinstance(definition, Record):
            return read_record(
                text,
                definition,
                lambda raw, field: checked_cell(self, raw, field, overflow, line),
                line,
            )
        if match := FILE.fullmatch(text):
            return self.file(match[1], kind, line)
        return literal_cell(text, kind, line)

    def file(self, ref: str, kind: Sort, line: int) -> str | bytes:
        file = decode_string(ref, line)
        if type(file) is not str or not is_safe_relative_path(file):
            raise VerificationError("Unsafe file fixture path.", stage="parse", line=line)
        directory = self.spec_path.parent.resolve()
        try:
            path = (directory / file.replace("\\", "/")).resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise VerificationError(
                "Missing or unsafe file fixture.", stage="parse", line=line
            ) from error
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
    if (text == "None" and (kind is NoneType or kind in OPTIONALS)) or (
        text == "unit" and kind is NoneType
    ):
        return None
    scalar = OPTIONALS.get(kind, kind)
    if scalar is bool and text in {"true", "false"}:
        return text == "true"
    if scalar is float and (re.fullmatch(DECIMAL, text) or re.fullmatch(r"-?[0-9]+", text)):
        return float(text)
    if scalar == BUFFER and text.startswith("[") and text.endswith("]"):
        return [literal_cell(part, int, line) for part in comma_parts(text[1:-1])]
    if scalar in {str, bytes} and STRING.fullmatch(text):
        value = decode_string(text, line)
        if type(value) is scalar:
            return value
        if scalar is bytes:
            return value.encode()
    if scalar in INTEGERS and INTEGER.fullmatch(text):
        return integer_cell(text, scalar, line)
    raise VerificationError(
        f"Expected a {annotation_name(kind)} example cell, got {text!r}.", stage="parse", line=line
    )


def integer_cell(text: str, kind: Sort, line: int) -> int:
    base = 16 if text.lstrip("-").lower().startswith("0x") else 10
    try:
        value = int(text.replace(",", "").replace("_", ""), base)
    except ValueError as error:
        raise VerificationError(
            "Example integer literal is too large.", stage="parse", line=line
        ) from error
    if not accepts(kind, value):
        raise VerificationError(
            f"Example {value} is outside {annotation_name(kind)}.", stage="parse", line=line
        )
    return value


def validate_table_headers(headers, signature: Signature, line: int) -> list[str]:
    columns = [header.strip().strip("`") for header in headers]
    required = set(signature.parameters) - ports_for(signature).keys()
    if signature.return_annotation is not NoneType:
        required.add("returns")
    if len(columns) != len(set(columns)) or not required <= set(columns) <= required | {
        "seed",
        "stdin",
        "stdout",
        "stderr",
        "returns",
    }:
        raise VerificationError(
            f"Example headers must name {', '.join(sorted(required))} and optional seed, stdin, stdout, or stderr.",
            stage="parse",
            line=line,
        )
    return columns


def examples_for(spec: FunctionSpec, data: FixtureData) -> list[Example]:
    cases = [
        make_example(
            spec, case_cells(case.bindings, spec.fenced_cases.get(line, set()), line), line, data
        )
        for case, line in zip(spec.function.cases, spec.case_lines, strict=True)
    ]
    table = spec.function.examples
    if table is None:
        return cases
    columns = validate_table_headers(table.headers, spec.signature, spec.example_lines[0] - 2)
    rows = [
        make_example(spec, dict(zip(columns, row, strict=True)), line, data)
        for line, row in zip(spec.example_lines, table.rows, strict=True)
    ]
    return sorted(rows + cases, key=lambda example: example.line)


def case_cells(bindings: dict[str, str], fenced: set[str], line: int) -> dict[str, str]:
    if missing := fenced - bindings.keys():
        raise VerificationError(
            f"Missing fenced Case values for {sorted(missing)}.", stage="parse", line=line
        )
    return {name: FencedCell(text) if name in fenced else text for name, text in bindings.items()}


def make_example(
    spec: FunctionSpec, cells: dict[str, str], line: int, data: FixtureData
) -> Example:
    ports = ports_for(spec.signature)
    if extra := cells.keys() - (
        {"returns", "seed", "stdin", "stdout", "stderr", *spec.signature.parameters} - ports.keys()
    ):
        raise VerificationError(
            f"Unknown example bindings {sorted(extra)}.", stage="parse", line=line
        )
    args = []
    kwargs = {}
    omitted_positional = False
    for param in spec.signature.parameters.values():
        if param.name in ports:
            continue
        raw = cells.get(param.name, "")
        if not raw and not isinstance(raw, FencedCell):
            if param.default is Parameter.empty:
                raise VerificationError(
                    f"Missing required input {param.name!r}.", stage="parse", line=line
                )
            omitted_positional |= param.kind is Parameter.POSITIONAL_ONLY
            continue
        value = checked_cell(data, raw, param.annotation, spec.overflow, line)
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
    bound = spec.signature.bind(*args, **kwargs, **ports)
    bound.apply_defaults()
    returns = spec.signature.return_annotation
    expected = checked_cell(
        data,
        cells.get("returns", "None" if returns is NoneType else ""),
        returns,
        spec.overflow,
        line,
    )
    inputs = {name: value for name, value in bound.arguments.items() if name not in ports}
    seed = data.cell(cells.get("seed") or "0", int, line)
    if not 0 <= seed <= 2**63 - 1:
        raise VerificationError(
            "Example seed is outside the nonnegative 64-bit range.", stage="parse", line=line
        )
    stdin = data.cell(cells["stdin"], bytes, line) if "stdin" in cells else None
    stdout = data.cell(cells["stdout"], bytes, line) if "stdout" in cells else None
    stderr = data.cell(cells["stderr"], bytes, line) if "stderr" in cells else None
    return Example(
        spec.function.name,
        line,
        tuple(args),
        kwargs,
        inputs,
        expected,
        data.records,
        ports,
        seed,
        stdin,
        stdout,
        stderr,
    )


def checked_cell(data: FixtureData, text: str, kind: Sort, overflow: str, line: int) -> Value:
    value = data.cell(text, kind, line, overflow)
    if isinstance(data.records.get(kind), VariantUnion):
        return value
    if not accepts_value(kind, overflow, value):
        raise VerificationError(
            "Example value is outside its arithmetic domain.", stage="parse", line=line
        )
    return value


def namespace_for(code: CodeType, imports: dict | None = None) -> dict:
    name = f"_antivenin_verified_{uuid4().hex}"
    module = ModuleType(name)
    namespace = vars(module)
    namespace.update(
        {
            "__builtins__": {
                "__build_class__": __build_class__,
                "ValueError": ValueError,
                "ZeroDivisionError": ZeroDivisionError,
                "KeyError": KeyError,
                "RuntimeError": RuntimeError,
                "OverflowError": OverflowError,
                "IndexError": IndexError,
            },
            **SCALARS,
            "Annotated": Annotated,
            "Callable": Callable,
            "dataclass": dataclass,
            "Enum": Enum,
            "len": len,
            "list": list,
            **(imports or {}),
        }
    )
    # Dataclasses look up their module when classifying postponed annotations.
    sys.modules[name] = module
    try:
        exec(code, namespace)
    finally:
        sys.modules.pop(name)
    return namespace


def example_value(namespace: dict, example: Example) -> ExampleOutcome:
    host = VirtualHost(
        clock_ms=example.seed, rng=random.Random(example.seed), stdin=example.stdin or b""
    )
    ports = {name: getattr(host, port.parameter) for name, port in example.ports.items()}
    actual = namespace[example.function](
        *(as_python(arg, namespace) for arg in example.args),
        **{name: as_python(arg, namespace) for name, arg in example.kwargs.items()},
        **ports,
    )
    return ExampleOutcome(from_python(actual, example.records, namespace), host.stdout, host.stderr)


def matches_example(actual: ExampleOutcome, example: Example) -> bool:
    return (
        type(actual.value) is type(example.expected)
        and actual.value == example.expected
        and (example.stdout is None or actual.stdout == example.stdout)
        and (example.stderr is None or actual.stderr == example.stderr)
    )
