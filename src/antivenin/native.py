"""Run Core native test declarations and match negative verification outcomes."""

from dataclasses import dataclass
from types import NoneType

from verifiedmark import Diagnostic, SpecExpectFailure, parse_document
from verifiedmark.syntax import detect_fence_open

from .errors import IndeterminateDiagnostic
from .value_types import Sort

EXPECTED_FAILURE_KINDS = frozenset({"behavior", "tests"})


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
        and not isinstance(issue, IndeterminateDiagnostic)
        and issue.stage == expected.stage
        and (
            expected.contains is None
            or expected.contains in issue.message
            or expected.contains in (issue.target or "")
        )
    )


def expects_failures(expected: SpecExpectFailure | None, issues: list[Diagnostic]) -> bool:
    return (
        expected is not None
        and bool(issues)
        and all(
            not isinstance(issue, IndeterminateDiagnostic) and issue.stage == expected.stage
            for issue in issues
        )
        and any(expects_failure(expected, issue) for issue in issues)
    )


def expected_parse_failure(text: str) -> SpecExpectFailure | None:
    """Recover a negative spec's expectation even when the rest cannot parse."""
    if "## expect failure" not in text.lower():
        return None
    fence = None
    section = ""
    sections = []
    directives = []
    for raw in text.splitlines():
        line = raw.strip()
        if fence is not None:
            if len(line) >= fence[1] and set(line) == {fence[0]}:
                fence = None
            continue
        if opening := detect_fence_open(line):
            fence = opening[:2]
        elif line.startswith("## "):
            section = line[3:].strip().lower()
            sections.append(section)
        elif section == "expect failure" and line.startswith("- "):
            directives.append(line)
    if (
        sections.count("expect failure") != 1
        or sections.count("tests") + sections.count("behavior") != 1
        or "interface" in sections
    ):
        return None
    keys = [line[2:].partition(":")[0].strip().lower() for line in directives]
    if len(set(keys)) != len(keys) or set(keys) - {"stage", "contains"}:
        return None
    projected = "\n".join(
        ["# NegativeTest", "## Expect Failure", *directives, "## Tests", "### `test() -> unit`"]
    )
    parsed = parse_document(projected)
    return parsed.spec.expect_failure if parsed.spec is not None else None
