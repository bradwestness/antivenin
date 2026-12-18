"""Compose explicit directory policies outermost-first."""

from dataclasses import replace
from os.path import abspath
from pathlib import Path

from verifiedmark import SpecDocument, SpecPermissions, parse_document

from .document import MarkdownAdapter, adapt
from .errors import VerificationError

MANIFEST = "_package.py.v.md"
SUPPORTED = {"clock", "db", "rng"}


def ancestor_directories(path: Path) -> list[Path]:
    directories = list(Path(abspath(path)).parents)
    for index, directory in enumerate(directories):
        if (directory / "pyproject.toml").is_file() or (directory / ".git").exists():
            return list(reversed(directories[: index + 1]))
    return list(reversed(directories))


def parse_manifest(path: Path) -> SpecDocument:
    if path.resolve().parent != path.parent.resolve():
        raise VerificationError(
            "Directory manifest resolves outside its directory.", stage="dependencies"
        )
    prepared, markdown = adapt(path.read_text(encoding="utf-8"))
    result = parse_document(prepared, spec_path=str(path))
    if result.spec is None:
        message = result.diagnostics[0].message
        raise VerificationError(f"Directory manifest {path}: {message}", stage="parse")
    validate_manifest(path, result.spec, markdown)
    return result.spec


def validate_manifest(path: Path, document: SpecDocument, markdown: MarkdownAdapter) -> None:
    if document.document_kind != "manifest" or markdown.sections - {"permissions", "limits"}:
        raise VerificationError(
            "Directory manifests declare permissions and limits.", stage="parse"
        )
    if path.with_name(path.name.removesuffix(".v.md")).exists():
        raise VerificationError(
            "A directory manifest cannot have a Python implementation.", stage="export"
        )
    if document.limits.overflow != "unbounded" or document.limits.directives:
        raise VerificationError(
            "Only unbounded arithmetic is supported in directory limits.", stage="parse"
        )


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
    if effective - SUPPORTED:
        raise VerificationError(
            f"Unsupported Python capabilities {sorted(effective - SUPPORTED)}.",
            stage="capabilities",
        )
    return effective


def effective_document(path: Path, doc: SpecDocument) -> SpecDocument:
    ceiling = None
    for directory in ancestor_directories(path):
        manifest = directory / MANIFEST
        if manifest.exists() and manifest != Path(abspath(path)):
            inherited = parse_manifest(manifest)
            ceiling = apply_permissions(ceiling, inherited.permissions)
    allowed = apply_permissions(ceiling, doc.permissions)
    return replace(doc, permissions=SpecPermissions("only", sorted(allowed) or ["pure"]))
