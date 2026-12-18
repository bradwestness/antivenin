"""Inspect the solver selected for verification."""

import shutil
import subprocess
from pathlib import Path


def solver_version(executable: str) -> tuple[Path, str]:
    found = shutil.which(executable)
    if found is None:
        raise ValueError(f"Could not find Z3 executable {executable!r}.")
    path = Path(found).absolute()
    try:
        result = subprocess.run(
            [str(path), "--version"],
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=8,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"Z3 did not report its version: {path}") from error

    version = result.stdout.strip()
    if result.returncode or not version.startswith("Z3 version "):
        detail = result.stderr.strip() or version or f"exit status {result.returncode}"
        raise ValueError(f"Could not read the Z3 version from {path}: {detail}")
    return path, version
