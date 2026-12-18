"""Instantiate a verified Python callee with caller arguments and a precondition."""

from dataclasses import dataclass
from inspect import Signature
from types import NoneType

from .arithmetic import at_boundary
from .errors import VerificationError
from .logic import Term, conditional, conjunction, literal
from .safety import Requirement
from .value_types import NamedType, OptionalType


@dataclass(frozen=True)
class Callee:
    name: str
    signature: Signature
    result: Term
    precondition: Term
    parameters: dict[str, Term]
    overflow: str

    def apply(self, args: list[Term], kwargs: dict[str, Term], line: int) -> Term:
        try:
            bound = self.signature.bind(*args, **kwargs)
            bound.apply_defaults()
        except TypeError as error:
            raise VerificationError(f"Invalid call to {self.name!r}: {error}", line=line) from error
        values = {
            name: at_boundary(
                value if isinstance(value, Term) else literal(value),
                param.annotation,
                self.overflow,
                line,
            )
            for name, param in self.signature.parameters.items()
            for value in (bound.arguments[name],)
        }
        bindings = " ".join(
            f"({symbol.smt} {values[name].smt})"
            for name, symbol in self.parameters.items()
            if symbol.sort is not NoneType
        )
        checks = tuple(check for value in values.values() for check in value.checks)
        conditions = [
            Requirement(instantiate(check.formula, bindings), check.message, line)
            for check in self.precondition.checks
        ]
        conditions.append(
            Requirement(
                instantiate(self.precondition.smt, bindings),
                f"Call to {self.name!r} may violate its Given preconditions.",
                line,
            )
        )
        smt = "" if self.result.sort is NoneType else instantiate(self.result.smt, bindings)
        return Term(self.result.sort, smt, checks + tuple(conditions))


def instantiate(smt: str, bindings: str) -> str:
    return f"(let ({bindings}) {smt})" if bindings else smt


def callable_model(spec, names, paths, proof) -> Callee | None:
    signature = spec.signature
    if isinstance(signature.return_annotation, (NamedType, OptionalType)) or any(
        isinstance(param.annotation, (NamedType, OptionalType))
        for param in signature.parameters.values()
    ):
        return None
    result = paths[-1].value
    for path in reversed(paths[:-1]):
        result = conditional(conjunction(list(path.guards)), path.value, result, spec.function.line)
    checks = tuple(
        Requirement(item.postcondition.smt, item.message, item.line) for item in proof.entry_checks
    )
    precondition = Term(bool, proof.given.smt, checks)
    return Callee(spec.function.name, signature, result, precondition, names, spec.overflow)
