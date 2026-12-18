"""Run Core native test declarations and match negative verification outcomes."""

from dataclasses import dataclass
from types import NoneType

from verifiedmark import Diagnostic, SpecExpectFailure

from .value_types import Sort


@dataclass(frozen=True)
class NativeTest:
    name: str
    line: int
    returns: Sort


def run_native(namespace: dict, test: NativeTest, spec: str) -> Diagnostic | None:
    expected = None if test.returns is NoneType else True
    try:
        actual = namespace[test.name]()
    except AssertionError:
        return Diagnostic(
            "scenario",
            "Native test assertion failed.",
            spec=spec,
            target=test.name,
            line=test.line,
            witness={"kind": "example", "seed": 0, "inputs": {}},
        )
    if type(actual) is not type(expected) or actual != expected:
        return Diagnostic(
            "scenario",
            "Native test did not return the expected success value.",
            spec=spec,
            target=test.name,
            line=test.line,
            witness={
                "kind": "example",
                "seed": 0,
                "inputs": {},
                "expected": expected,
                "actual": actual,
            },
        )
    return None


def expects_failure(expected: SpecExpectFailure | None, issue: Diagnostic) -> bool:
    return (
        expected is not None
        and issue.stage == expected.stage
        and (
            expected.contains is None
            or expected.contains in issue.message
            or expected.contains in (issue.target or "")
        )
    )
