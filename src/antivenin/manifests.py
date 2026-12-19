"""Compose explicit directory policies outermost-first."""

import hashlib
from dataclasses import replace
from os.path import abspath
from pathlib import Path

from verifiedmark import SpecDocument, SpecPermissions, parse_document

from .document import MarkdownAdapter, adapt
from .errors import VerificationError
from .overflow_policy import narrower_overflow

MANIFEST = "_package.py.v.md"


def ancestor_directories(path: Path) -> list[Path]:
    path = Path(abspath(path))
    root = workspace_root(path)
    return [directory for directory in reversed(path.parents) if directory.is_relative_to(root)]


def workspace_root(path: Path) -> Path:
    for directory in path.parents:
        if (directory / ".git").exists():
            return directory
    return next(
        (directory for directory in path.parents if (directory / "pyproject.toml").is_file()),
        path.parent,
    )


def parse_manifest(path: Path) -> tuple[SpecDocument, MarkdownAdapter]:
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise VerificationError(
            "Missing or unsafe directory manifest.", stage="dependencies"
        ) from error
    if resolved.parent != path.parent.resolve():
        raise VerificationError(
            "Directory manifest resolves outside its directory.", stage="dependencies"
        )
    prepared, markdown = adapt(path.read_text(encoding="utf-8"))
    result = parse_document(prepared, spec_path=str(path))
    if result.spec is None:
        message = result.diagnostics[0].message
        raise VerificationError(f"Directory manifest {path}: {message}", stage="parse")
    validate_manifest(path, result.spec, markdown)
    return result.spec, markdown


def validate_manifest(path: Path, document: SpecDocument, markdown: MarkdownAdapter) -> None:
    if document.document_kind != "manifest" or markdown.sections - {
        "permissions",
        "limits",
        "bindings",
        "imports",
        "topology",
    }:
        raise VerificationError(
            "Directory manifests declare permissions, limits, and dependency policies.",
            stage="parse",
        )
    if path.with_name(path.name.removesuffix(".v.md")).exists():
        raise VerificationError(
            "A directory manifest cannot have a Python implementation.", stage="export"
        )
    if document.limits.directives:
        raise VerificationError("Unknown Python limit directive.", stage="parse")


def apply_permissions(parent: set[str] | None, permissions: SpecPermissions) -> set[str]:
    declared = {cap.lower() for cap in permissions.capabilities}
    denied = {cap.lower() for cap in permissions.denied}
    if declared == {"pure"}:
        declared = set()
    elif "pure" in declared:
        raise VerificationError("Pure must be declared by itself.", stage="capabilities")
    inherited = set() if parent is None else parent
    wanted = declared if permissions.mode == "only" else inherited | declared
    effective = wanted - denied
    if parent is not None and effective - parent:
        raise VerificationError(
            f"Permissions widen the directory ceiling with {sorted(effective - parent)}.",
            stage="parse",
        )
    return effective


def compose_overflow(parent: str, doc: SpecDocument, markdown: MarkdownAdapter) -> str:
    if not markdown.explicit_overflow:
        return parent
    child = doc.limits.overflow
    if not narrower_overflow(parent, child):
        raise VerificationError(
            f"Overflow mode {child!r} conflicts with the inherited {parent!r} limit.", stage="parse"
        )
    return child


def manifest_digests(path: Path) -> tuple[tuple[str, str], ...]:
    root = workspace_root(path.resolve())
    digests = []
    for directory in ancestor_directories(path):
        manifest = directory / MANIFEST
        if (manifest.exists() or manifest.is_symlink()) and manifest != Path(abspath(path)):
            resolved = manifest.resolve(strict=True)
            rel = resolved.relative_to(root).as_posix()
            digests.append((rel, f"sha256:{hashlib.sha256(resolved.read_bytes()).hexdigest()}"))
    return tuple(digests)


def effective_document(path: Path, doc: SpecDocument, markdown: MarkdownAdapter) -> SpecDocument:
    ceiling = None
    overflow = "unbounded"
    bindings = {}
    for directory in ancestor_directories(path):
        manifest = directory / MANIFEST
        if (manifest.exists() or manifest.is_symlink()) and manifest != Path(abspath(path)):
            inherited, manifest_markdown = parse_manifest(manifest)
            ceiling = apply_permissions(ceiling, inherited.permissions)
            overflow = compose_overflow(overflow, inherited, manifest_markdown)
            bindings.update({binding.interface: binding for binding in inherited.bindings})
    allowed = apply_permissions(ceiling, doc.permissions)
    limits = replace(doc.limits, overflow=compose_overflow(overflow, doc, markdown))
    bindings.update({binding.interface: binding for binding in doc.bindings})
    return replace(
        doc,
        name=doc.name.split(maxsplit=1)[0],
        limits=limits,
        permissions=SpecPermissions("only", sorted(allowed) or ["pure"]),
        bindings=list(bindings.values()),
    )
