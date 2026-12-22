"""Errors that become diagnostics at the verification boundary."""

from pathlib import Path

from verifiedmark import Diagnostic


class IndeterminateDiagnostic(Diagnostic):
    """A solver result that cannot satisfy an expected verification failure."""


class VerificationError(ValueError):
    diagnostic_type = Diagnostic

    def __init__(self, message: str, *, stage: str = "check", line: int | None = None):
        super().__init__(message)
        self.stage = stage
        self.line = line

    def diagnostic(
        self,
        spec: Path,
        *,
        file: Path | None = None,
        target: str | None = None,
        line: int | None = None,
    ) -> Diagnostic:
        return self.diagnostic_type(
            stage=self.stage,
            message=str(self),
            spec=str(spec),
            file=str(file) if file is not None else None,
            target=target,
            line=self.line if line is None else line,
        )


class SolverIndeterminate(VerificationError):
    diagnostic_type = IndeterminateDiagnostic

    def __init__(self, message: str):
        super().__init__(message, stage="proof")


GATES = (
    "parse",
    "dependencies",
    "check",
    "capabilities",
    "export",
    "proof",
    "budget",
    "scenario",
    "simulate",
    "vacuity",
    "coverage",
    "mutation",
)


def earliest_diagnostics(issues: list[Diagnostic]) -> list[Diagnostic]:
    if not issues:
        return []
    stages = {name: index for index, name in enumerate(GATES)}
    priority = min(stages.get(issue.stage, len(stages)) for issue in issues)
    return [issue for issue in issues if stages.get(issue.stage, len(stages)) == priority]
