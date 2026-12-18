"""Proof obligations attached to partial operations."""

from dataclasses import dataclass, replace

from .value_types import IntWidth


@dataclass(frozen=True)
class RequirementAlternative:
    """An equivalent check when the assumption holds."""

    assumption: str
    formula: str


@dataclass(frozen=True)
class Requirement:
    formula: str
    message: str
    line: int | None
    alternative: RequirementAlternative | None = None

    def guarded_by(self, condition: str) -> "Requirement":
        alternative = self.alternative
        if alternative is not None:
            alternative = replace(alternative, formula=f"(=> {condition} {alternative.formula})")
        return replace(self, formula=f"(=> {condition} {self.formula})", alternative=alternative)


def under(requirements: tuple[Requirement, ...], condition: str) -> tuple[Requirement, ...]:
    if condition == "true":
        return requirements
    return tuple(check.guarded_by(condition) for check in requirements)


def integer_range(smt: str, width: IntWidth) -> str:
    return f"(and (<= (- {-width.minimum}) {smt}) (<= {smt} {width.maximum}))"


def fits(smt: str, width: IntWidth, line: int | None) -> Requirement:
    return Requirement(
        integer_range(smt, width), f"Value can overflow signed {width.value}-bit integer.", line
    )
