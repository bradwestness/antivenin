"""Types shared by the Python interface, verifier, and deterministic runner."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import isfinite
from types import GenericAlias, NoneType, UnionType


class IntWidth(Enum):
    I32 = 32
    I64 = 64

    @property
    def minimum(self) -> int:
        return -(1 << (self.value - 1))

    @property
    def maximum(self) -> int:
        return (1 << (self.value - 1)) - 1


FIXED_INTS = {f"i{width.value}": width for width in IntWidth}
INTEGERS = {int, *IntWidth}
BUFFER = list[int]
OPTIONAL_INT = int | None
OPTIONAL_BOOL = bool | None
OPTIONAL_BYTES = bytes | None
OPTIONALS = {
    OPTIONAL_INT: int,
    OPTIONAL_BOOL: bool,
    OPTIONAL_BYTES: bytes,
    str | None: str,
    float | None: float,
}
SCALARS = {"int": int, "bool": bool, "str": str, "bytes": bytes, "float": float}
SORT_NAMES = {
    int: "int",
    bool: "bool",
    str: "str",
    bytes: "bytes",
    float: "float",
    BUFFER: "list[int]",
    NoneType: "None",
    **{kind: f"{payload.__name__} | None" for kind, payload in OPTIONALS.items()},
    **{width: name for name, width in FIXED_INTS.items()},
}


@dataclass(frozen=True)
class NamedType:
    name: str


@dataclass(frozen=True)
class OptionalType:
    payload: NamedType


@dataclass(frozen=True)
class RecordValue:
    kind: NamedType
    fields: tuple[tuple[str, Value], ...]


@dataclass(frozen=True)
class EnumValue:
    kind: NamedType
    member: str


Sort = type | UnionType | GenericAlias | IntWidth | NamedType | OptionalType
Value = int | bool | str | bytes | float | list[int] | EnumValue | RecordValue | None


class Port(Enum):
    CLOCK = ("clock", "clock", (), int)
    LOAD = ("load", "db", (int,), OPTIONAL_INT)
    STORE = ("store", "db", (int, int), NoneType)
    RNG = ("rand_int", "rng", (int, int), int)
    DB_GET = ("db_get", "db", (str,), OPTIONAL_BYTES)
    DB_PUT = ("db_put", "db", (str, bytes), NoneType)
    FS_READ = ("fs_read", "fs", (str,), OPTIONAL_BYTES)
    FS_WRITE = ("fs_write", "fs", (str, bytes), NoneType)
    HTTP_REQUEST = ("http_request", "http", (str, str, bytes), OPTIONAL_BYTES)
    HTTP_STATUS = ("http_status", "http", (), OPTIONAL_INT)
    WRITE_STDOUT = ("write_stdout", "io", (bytes,), NoneType)

    def __init__(self, parameter, capability, inputs, returns):
        self.parameter = parameter
        self.capability = capability
        self.inputs = inputs
        self.returns = returns

    @property
    def annotation(self) -> str:
        inputs = ", ".join(SORT_NAMES[sort] for sort in self.inputs)
        return f"Callable[[{inputs}], {SORT_NAMES[self.returns]}]"


def accepts(sort: Sort, value: Value) -> bool:
    actual = type(value)
    if isinstance(sort, IntWidth):
        return actual is int and sort.minimum <= value <= sort.maximum
    if isinstance(sort, NamedType):
        return isinstance(value, (EnumValue, RecordValue)) and value.kind == sort
    if sort == BUFFER:
        return actual is list and all(type(item) is int for item in value)
    if isinstance(sort, OptionalType):
        return value is None or accepts(sort.payload, value)
    return actual is sort or (sort in OPTIONALS and actual in {NoneType, OPTIONALS[sort]})


def annotation_name(annotation: Sort | Port) -> str:
    if isinstance(annotation, Port):
        return annotation.annotation
    if isinstance(annotation, NamedType):
        return annotation.name
    if isinstance(annotation, OptionalType):
        return f"{annotation.payload.name} | None"
    return SORT_NAMES[annotation]


def payload_type(kind: Sort) -> Sort | None:
    return kind.payload if isinstance(kind, OptionalType) else OPTIONALS.get(kind)


def optional_type(payload: Sort) -> Sort | None:
    if isinstance(payload, NamedType):
        return OptionalType(payload)
    return next((kind for kind, scalar in OPTIONALS.items() if scalar == payload), None)


def report_value(value: Value):
    if isinstance(value, RecordValue):
        return {name: report_value(field) for name, field in value.fields}
    if isinstance(value, EnumValue):
        return value.member
    if type(value) is float and not isfinite(value):
        return str(value)
    return list(value) if type(value) is bytes else value


def report_inputs(values: dict[str, Value]) -> dict:
    return {name: report_value(value) for name, value in values.items()}
