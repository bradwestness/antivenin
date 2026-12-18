"""Invoke Z3 with a bounded per-query budget."""

import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

from .errors import SolverIndeterminate, VerificationError
from .proof_cache import ProofCache, executable_digest, is_proved, remember_proof
from .solver_check import solver_version

DEFAULT_TIMEOUT_MS = 5000
MAX_TIMEOUT_MS = 2**31 - 1


@dataclass(frozen=True)
class Solver:
    executable: str
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    cache: ProofCache | None = None
    cache_scope: str = ""

    def __post_init__(self) -> None:
        if type(self.timeout_ms) is not int or not 1 <= self.timeout_ms <= MAX_TIMEOUT_MS:
            raise ValueError(f"Solver timeout must be an integer from 1 to {MAX_TIMEOUT_MS} ms.")

    def with_cache(self, directory: Path) -> "Solver":
        try:
            path, version = solver_version(self.executable)
            identity = f"{path}\0{version}\0{executable_digest(path)}"
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            cache = ProofCache(directory.resolve(strict=True), identity)
        except (OSError, RuntimeError, ValueError):
            return self
        return replace(self, executable=str(path), cache=cache)


SolverInput = str | Solver


def query(z3: SolverInput, script: str) -> str:
    solver = z3 if isinstance(z3, Solver) else Solver(z3)
    try:
        process = subprocess.run(
            [solver.executable, "-in", "-smt2"],
            input=_with_budget(script, solver.timeout_ms),
            text=True,
            capture_output=True,
            timeout=solver.timeout_ms / 1000 + 3,
            check=False,
        )
    except OSError as error:
        raise VerificationError(
            f"Could not run Z3 ({solver.executable!r}): {error.strerror}.", stage="tool"
        ) from error
    except subprocess.TimeoutExpired as error:
        raise SolverIndeterminate("Z3 exceeded the subprocess time limit.") from error
    output = process.stdout.strip()
    head, _, tail = output.partition("\n")
    if head == "unknown":
        detail = tail.partition("\n")[0]
        reason = (
            detail.removeprefix('(:reason-unknown "').removesuffix('")')
            if detail.startswith("(:reason-unknown ")
            else ""
        )
        suffix = f" ({reason})" if reason else ""
        raise SolverIndeterminate(f"Z3 could not decide the obligation{suffix}.")
    if process.returncode or process.stderr or "(error" in output:
        detail = (process.stderr.strip() or output).splitlines()
        raise VerificationError(
            f"Z3 failed: {detail[0] if detail else process.returncode}", stage="tool"
        )
    return output


def _with_budget(script: str, timeout_ms: int) -> str:
    option = f"(set-option :timeout {timeout_ms})\n"
    first, _, remainder = script.partition("\n")
    if first.startswith("(set-logic "):
        return f"{first}\n{option}{remainder}"
    return option + script


def status(z3: SolverInput, script: str, *, cacheable: bool = False) -> str:
    entry = None
    if cacheable and isinstance(z3, Solver) and z3.cache is not None and z3.cache_scope:
        entry = z3.cache.entry(z3.cache_scope, z3.timeout_ms, script)
        if is_proved(entry):
            return "unsat"
    verdict, _, _ = query(z3, f"{script}(check-sat)\n(get-info :reason-unknown)\n").partition("\n")
    if verdict not in {"sat", "unsat"}:
        raise VerificationError("Invalid status returned by Z3.", stage="tool")
    if verdict == "unsat" and entry is not None:
        remember_proof(entry)
    return verdict
