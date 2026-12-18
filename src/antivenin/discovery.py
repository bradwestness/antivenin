"""Discover specification inputs and protect implicit Git review pairs."""

import os
from pathlib import Path

from verifiedmark import Diagnostic

SUFFIX = ".py.v.md"
IGNORED = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "build", "dist"}


def discover(
    paths: list[Path], *, required: set[Path] | None = None
) -> tuple[list[Path], list[Diagnostic]]:
    found = set(required or ())
    diagnostics = []
    for path in paths:
        if required:
            path = Path(os.path.abspath(path))
        if path in found:
            continue
        if path.is_dir():
            found.update(
                candidate
                for candidate in path.rglob(f"*{SUFFIX}")
                if not IGNORED.intersection(candidate.relative_to(path).parts)
                and candidate.is_file()
            )
        elif path.is_file() and path.name.endswith(SUFFIX):
            found.add(path)
        else:
            diagnostics.append(
                Diagnostic("tool", f"Expected a directory or a {SUFFIX} file.", spec=str(path))
            )
    if not found and not diagnostics:
        diagnostics.append(Diagnostic("tool", f"No *{SUFFIX} specifications found."))
    return sorted(found), diagnostics


def missing_review_pair(spec: Path) -> Diagnostic:
    return Diagnostic(
        "export",
        "Collapsed Python implementation requires a regular, local paired behavior specification.",
        spec=str(spec),
        file=str(spec.with_suffix("").with_suffix("")),
    )


def local_review_pair(spec: Path) -> bool:
    source = spec.with_name(spec.name.removesuffix(".v.md"))
    return all(_regular_local_file(path) for path in (source, spec))


def _regular_local_file(path: Path) -> bool:
    try:
        return path.is_file() and path.resolve() == path
    except (OSError, RuntimeError):
        return False
