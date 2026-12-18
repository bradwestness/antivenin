"""Errors that become diagnostics at the verification boundary."""

from pathlib import Path

from verifiedmark import Diagnostic


class VerificationError(ValueError):
    def __init__(self, message: str, *, stage: str = "check", line: int | None = None):
        super().__init__(message)
        self.stage = stage
        self.line = line

    def diagnostic(
        self, spec: Path, *, file: Path | None = None, target: str | None = None
    ) -> Diagnostic:
        return Diagnostic(
            stage=self.stage,
            message=str(self),
            spec=str(spec),
            file=str(file) if file is not None else None,
            target=target,
            line=self.line,
        )
