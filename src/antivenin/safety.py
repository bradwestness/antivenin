"""Proof obligations attached to partial operations."""

from dataclasses import dataclass

from .value_types import IntWidth


@dataclass(frozen=True)
class Requirement:
    formula: str
    message: str
    line: int | None


def under(requirements: tuple[Requirement, ...], condition: str) -> tuple[Requirement, ...]:
    if condition == "true":
        return requirements
    return tuple(
        Requirement(f"(=> {condition} {check.formula})", check.message, check.line)
        for check in requirements
    )


def integer_range(smt: str, width: IntWidth) -> str:
    return f"(and (<= (- {-width.minimum}) {smt}) (<= {smt} {width.maximum}))"


def fits(smt: str, width: IntWidth, line: int | None) -> Requirement:
    return Requirement(
        integer_range(smt, width), f"Value can overflow signed {width.value}-bit integer.", line
    )
