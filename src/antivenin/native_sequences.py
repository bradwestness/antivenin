"""Map native string and byte methods to Core's exact sequence predicates."""

from .errors import VerificationError
from .logic import Term, binary, sequence_call, unary
from .safety import Requirement

PREFIX = {"startswith": "starts_with", "endswith": "ends_with"}
CLASSIFY = {
    "isascii": "is_ascii",
    "isalnum": "is_ascii_alphanumeric",
    "isprintable": "is_ascii_printable",
}
METHODS = PREFIX.keys() | CLASSIFY.keys()


def lower_method(
    name: str, value: Term, args: list[Term], kwargs: dict[str, Term], line: int
) -> Term:
    desired = 1 if name in PREFIX else 0
    if kwargs or len(args) != desired:
        raise VerificationError(f"{name} requires {desired} positional argument(s).", line=line)
    if name in PREFIX:
        return sequence_call(PREFIX[name], [value, *args], line)
    predicate = sequence_call(CLASSIFY[name], [value], line)
    if name == "isalnum":
        predicate = binary(
            "and", unary("not", sequence_call("is_empty", [value], line)), predicate, line
        )
    if name == "isprintable" and value.sort is not str:
        raise VerificationError("Only strings have an isprintable method.", line=line)
    if name != "isascii" and value.sort is str:
        domain = sequence_call("is_ascii", [value], line)
        issue = Requirement(domain.smt, f"{name} requires proven ASCII text in this profile.", line)
        return Term(bool, predicate.smt, (*predicate.checks, issue))
    return predicate
