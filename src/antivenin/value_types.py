"""Types shared by the Python interface, verifier, and deterministic runner."""

from enum import Enum
from types import NoneType, UnionType

OPTIONAL_INT = int | None
OPTIONAL_BOOL = bool | None
OPTIONALS = {OPTIONAL_INT: int, OPTIONAL_BOOL: bool}
SCALARS = {"int": int, "bool": bool, "str": str, "bytes": bytes}
SORT_NAMES = {
    int: "int",
    bool: "bool",
    str: "str",
    bytes: "bytes",
    NoneType: "None",
    OPTIONAL_INT: "int | None",
    OPTIONAL_BOOL: "bool | None",
}
Sort = type | UnionType
Value = int | bool | str | bytes | None


class Port(Enum):
    CLOCK = ("clock", "clock", (), int)
    LOAD = ("load", "db", (int,), OPTIONAL_INT)
    STORE = ("store", "db", (int, int), NoneType)
    RNG = ("rand_int", "rng", (int, int), int)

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
    return actual is sort or (sort in OPTIONALS and actual in {NoneType, OPTIONALS[sort]})


def annotation_name(annotation: Sort | Port) -> str:
    return annotation.annotation if isinstance(annotation, Port) else SORT_NAMES[annotation]


def report_value(value: Value) -> int | bool | str | list[int] | None:
    return list(value) if type(value) is bytes else value


def report_inputs(values: dict[str, Value]) -> dict:
    return {name: report_value(value) for name, value in values.items()}
