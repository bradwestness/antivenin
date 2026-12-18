"""Lower calls to explicitly injected host capability ports."""

from verifiedmark.syntax import is_safe_relative_path

from .arithmetic import at_boundary
from .errors import VerificationError
from .logic import Term
from .safety import Requirement, RequirementAlternative
from .sequences import ascii_predicate, decode, path_predicate
from .value_types import Port


def lower_port_call(
    port: Port,
    args: list[Term],
    kwargs: dict[str, Term],
    line: int,
    overflow: str,
    symbols: dict[str, Term],
) -> Term:
    if kwargs or len(args) != len(port.inputs):
        raise VerificationError(f"Invalid call to capability port {port.parameter!r}.", line=line)
    checks = tuple(
        check
        for arg, kind in zip(args, port.inputs, strict=True)
        for check in at_boundary(arg, kind, overflow, line).checks
    )
    if port is Port.RNG:
        left, right = (arg.smt for arg in args)
        if not (left.isdecimal() and right.isdecimal() and int(left) <= int(right)):
            checks += (
                Requirement(f"(<= {left} {right})", "Virtual RNG bounds may be reversed.", line),
            )
    if port in {Port.FS_READ, Port.FS_WRITE}:
        path = args[0].smt
        if not (path.startswith('"') and is_safe_relative_path(decode(path, str))):
            checks += (
                Requirement(
                    path_predicate(path),
                    "Virtual filesystem path may escape its root.",
                    line,
                    # The ASCII alphanumeric alphabet contains no forbidden path characters.
                    RequirementAlternative(
                        ascii_predicate("is_ascii_alphanumeric", str, path),
                        f'(not (= {path} ""))',
                    ),
                ),
            )
    if port.returns is type(None):
        return Term(port.returns, "", checks)
    value = f"host{len(symbols)}"
    symbols[value] = Term(port.returns, value)
    if port is Port.RNG:
        lower, upper = (arg.smt for arg in args)
        # A fresh integer clamped to the interval represents every possible
        # RNG result. The independent bound check still rejects reversed input.
        value = f"(ite (< {value} {lower}) {lower} (ite (> {value} {upper}) {upper} {value}))"
    return Term(port.returns, value, checks)
