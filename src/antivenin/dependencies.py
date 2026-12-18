"""Resolve Core imports and bindings within one workspace before checking source."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from verifiedmark import SpecDocument, parse_document, validate_report
from verifiedmark.syntax import is_safe_relative_path

from .document import MarkdownAdapter, adapt, declared_capabilities
from .errors import VerificationError
from .manifests import ancestor_directories, effective_document, workspace_root
from .overflow_policy import narrower_overflow
from .preflight import validate_executable_syntax

if TYPE_CHECKING:
    from .verification import CheckedModule

FOREIGN = {
    ".rs.v.md": ("rust", "verifiedmark-rust/0.2", "plimsoll"),
    ".cs.v.md": ("dotnet", "verifiedmark-dotnet/0.2", "floorplan"),
    ".wasm.v.md": ("wasm", "verifiedmark-wasm/0.2", "terrane"),
}
MODULE = re.compile(r"[A-Za-z_0-9-]+(?:/[A-Za-z_0-9-]+)*")
NAMED = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
PORTABLE = {"bool", "i32", "i64", "int", "f64", "bytes", "string", "unit"}
NONPORTABLE = {
    "buf",
    "decimal",
    "usize",
    "isize",
    "f32",
    "i8",
    "i16",
    "i128",
    "u8",
    "u16",
    "u32",
    "u64",
    "u128",
}
EDGE = re.compile(r"([\w/-]+)\s*-->\|([^|]+)\|\s*([\w/-]+)")


@dataclass(frozen=True)
class Dependency:
    path: Path
    document: SpecDocument
    markdown: MarkdownAdapter | None
    capabilities: frozenset[str]
    digest: str = ""


@dataclass(frozen=True)
class Link:
    alias: str
    contract: Dependency
    artifact: Dependency


@dataclass
class Dependencies:
    root: Path
    nodes: dict[Path, Dependency] = field(default_factory=dict)
    links: dict[Path, dict[str, Link]] = field(default_factory=dict)
    bindings: dict[Path, tuple[Dependency, Dependency]] = field(default_factory=dict)
    declared_bindings: dict[Path, list[tuple[Dependency, Dependency]]] = field(default_factory=dict)
    binding_types: dict[Path, str | None] = field(default_factory=dict)
    active: set[Path] = field(default_factory=set)
    checked: dict[Path, CheckedModule] = field(default_factory=dict)
    refinements: dict[Path, list[tuple[Dependency, str | None]]] = field(default_factory=dict)

    def visit(self, node: Dependency) -> None:
        if node.path in self.active:
            raise problem(f"Dependency cycle at {node.document.name!r}.")
        if node.path in self.links:
            return
        self.active.add(node.path)
        self.add_bindings(node.path, node.document)
        self.add_refinements(node)
        links = {}
        for reference in node.document.imports:
            target = self.load(self.confined(node.path.parent, reference.path, reference.line))
            self.check_edge(node, target, reference.allow, reference.line)
            concrete = self.bound(target, reference.line)
            alias = reference.alias or target.document.name.rsplit("/", 1)[-1]
            if alias in links:
                raise problem(f"Duplicate import alias {alias!r}.", reference.line)
            links[alias] = Link(alias, target, concrete)
            self.visit(target)
            if concrete is not target:
                self.visit(concrete)
        self.links[node.path] = links
        self.active.remove(node.path)

    def bound(self, target: Dependency, line: int) -> Dependency:
        if target.document.document_kind == "interface":
            if target.path not in self.bindings:
                raise problem(f"Unbound interface {target.document.name!r}.", line)
            return self.bindings[target.path][1]
        if target.document.document_kind != "behavior":
            raise problem(
                f"Imported {target.document.name!r} must be a behavior or interface.", line
            )
        return target

    def check_edge(
        self, owner: Dependency, target: Dependency, allow: list[str], line: int
    ) -> None:
        allowed = frozenset(allow) - {"pure"} if allow else owner.capabilities
        if not target.capabilities <= owner.capabilities & allowed:
            raise problem(
                f"Import of {target.document.name!r} violates capability attenuation.", line
            )
        if not narrower_overflow(owner.document.limits.overflow, target.document.limits.overflow):
            raise problem(
                f"Import of {target.document.name!r} violates the overflow ceiling.", line
            )

    def confined(self, base: Path, raw: str, line: int | None = None) -> Path:
        if not is_safe_relative_path(raw, allow_parent=True):
            raise problem("Unsafe dependency path.", line)
        try:
            path = (base / raw.replace("\\", "/")).resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise problem(f"Missing or out-of-workspace dependency {raw!r}.", line) from error
        if not path.is_relative_to(self.root) or not path.is_file():
            raise problem(f"Missing or out-of-workspace dependency {raw!r}.", line)
        return path

    def load(self, path: Path) -> Dependency:
        if path not in self.nodes:
            node = load_dependency(path, self.root)
            if any(
                existing.document.name == node.document.name for existing in self.nodes.values()
            ):
                raise problem(f"Ambiguous dependency ID {node.document.name!r}.")
            self.nodes[path] = node
        return self.nodes[path]

    def by_name(self, here: Path, name: str, line: int) -> Dependency:
        if MODULE.fullmatch(name) is None:
            raise problem(f"Expected a portable module ID, received {name!r}.", line)
        basename = name.rsplit("/", 1)[-1]
        paths = {
            candidate
            for directory in ancestor_directories(here)
            for candidate in (directory / f"{name}.py.v.md", directory / f"{basename}.py.v.md")
        }
        matches = {
            self.load(path.resolve()).path: self.load(path.resolve())
            for path in sorted(paths)
            if path.is_file() and path.resolve().is_relative_to(self.root)
        }
        nodes = [node for node in matches.values() if node.document.name == name]
        if len(nodes) != 1:
            raise problem(f"Cannot resolve specification module {name!r}.", line)
        return nodes[0]

    def add_refinements(self, owner: Dependency) -> None:
        refinements = []
        for reference in owner.document.implements:
            interface = self.by_name(owner.path, reference.interface, reference.line)
            if interface.document.document_kind != "interface":
                raise problem("Implements must name an interface.", reference.line)
            if owner.capabilities - interface.capabilities:
                raise problem(
                    "Implementation permissions exceed the interface ceiling.", reference.line
                )
            if not narrower_overflow(
                interface.document.limits.overflow, owner.document.limits.overflow
            ):
                raise problem(
                    "Implementation arithmetic mode exceeds the interface limit.", reference.line
                )
            refinements.append((interface, reference.target))
            self.visit(interface)
        self.refinements[owner.path] = refinements

    def add_bindings(self, path: Path, document: SpecDocument) -> None:
        declared = []
        for binding in document.bindings:
            abstract = self.by_name(path, binding.interface, binding.line)
            module, separator, type_name = binding.implementation.partition("::")
            if separator and NAMED.fullmatch(type_name) is None:
                raise problem("Invalid qualified binding type.", binding.line)
            concrete = self.by_name(path, module, binding.line)
            target = type_name or None
            if (
                abstract.document.document_kind != "interface"
                or concrete.document.document_kind != "behavior"
            ):
                raise problem(
                    "A binding maps an interface to a concrete behavior module.", binding.line
                )
            if concrete.capabilities - abstract.capabilities:
                raise problem("Binding widens the interface capability ceiling.", binding.line)
            if not narrower_overflow(
                abstract.document.limits.overflow, concrete.document.limits.overflow
            ):
                raise problem("Binding widens the interface overflow ceiling.", binding.line)
            previous = self.bindings.get(abstract.path)
            if previous is not None and (
                previous[1].path != concrete.path or self.binding_types[abstract.path] != target
            ):
                raise problem(
                    "Conflicting interface bindings in the dependency graph.", binding.line
                )
            self.bindings[abstract.path] = abstract, concrete
            self.binding_types[abstract.path] = target
            declared.append((abstract, concrete))
        self.declared_bindings[path] = declared


def problem(message: str, line: int | None = None) -> VerificationError:
    return VerificationError(message, stage="dependencies", line=line)


def resolve(path: Path, doc: SpecDocument, markdown: MarkdownAdapter) -> Dependencies:
    path = path.resolve()
    graph = Dependencies(workspace_root(path))
    root = Dependency(path, doc, markdown, frozenset(declared_capabilities(doc)))
    graph.nodes[path] = root
    graph.visit(root)
    while pending := [
        node for pair in graph.bindings.values() for node in pair if node.path not in graph.links
    ]:
        for node in pending:
            graph.visit(node)
    for path in graph.links:
        if topology := graph.nodes[path].document.topology:
            check_topology(topology, topology_edges(graph, path))
    return graph


def topology_edges(graph: Dependencies, root: Path) -> set[tuple[str, str, frozenset[str]]]:
    edges = set()
    visited, pending = set(), [root]
    while pending:
        path = pending.pop()
        if path in visited:
            continue
        visited.add(path)
        owner = graph.nodes[path]
        pairs = list(graph.declared_bindings[path])
        for link in graph.links[path].values():
            pairs.append((owner, link.contract))
            if link.contract is not link.artifact:
                pairs.append((link.contract, link.artifact))
        for origin, target in pairs:
            pending.extend((origin.path, target.path))
            edges.add((origin.document.name, target.document.name, target.capabilities))
        pending.extend(interface.path for interface, _ in graph.refinements[path])
    return edges


def load_dependency(path: Path, workspace: Path) -> Dependency:
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig")
        if path.name.endswith(".py.v.md"):
            prepared, markdown = adapt(text)
            parsed = parse_document(prepared, spec_path=str(path))
            if parsed.spec is None:
                raise problem(f"Invalid dependency {path.name!r}: {parsed.diagnostics[0].message}")
            validate_executable_syntax(parsed.spec, markdown)
            document = effective_document(path, parsed.spec, markdown)
            return Dependency(
                path,
                document,
                markdown,
                frozenset(declared_capabilities(document)),
                hashlib.sha256(raw).hexdigest(),
            )
        foreign = next(
            (profile for suffix, profile in FOREIGN.items() if path.name.endswith(suffix)), None
        )
        if foreign is None:
            raise problem(f"No known profile for dependency {path.name!r}.")
        return load_foreign(path, raw, text, workspace, foreign)
    except (OSError, UnicodeError) as error:
        raise problem(f"Could not read dependency {path.name!r}: {error}") from error


def load_foreign(path: Path, raw: bytes, text: str, workspace: Path, foreign) -> Dependency:
    dialect, profile_id, tool = foreign
    parsed = parse_document(text, spec_path=str(path), profile=dialect)
    if parsed.spec is None:
        raise problem(f"Foreign specification {path.name!r} is invalid.")
    document = parsed.spec
    if document.document_kind != "behavior":
        raise problem("Different profiles must import an attested behavior module.")
    if any(
        not is_portable(kind)
        for fn in document.functions
        for kind in (fn.return_type, *(param.type for param in fn.parameters))
    ):
        raise problem("Foreign exports must use portable Core types.")
    attest(path, raw, workspace, profile_id, tool)
    capabilities = frozenset(document.permissions.capabilities) - {
        "pure",
        *document.permissions.denied,
    }
    return Dependency(path, document, None, capabilities, hashlib.sha256(raw).hexdigest())


def is_portable(kind: str) -> bool:
    # The foreign verifier attests that names resolve to concrete declared
    # types. Requiring an identifier at this boundary excludes generics and
    # modifiers that would need a separate ABI.
    return kind in PORTABLE or (kind not in NONPORTABLE and NAMED.fullmatch(kind) is not None)


def attest(path: Path, raw: bytes, workspace: Path, profile: str, tool: str) -> None:
    try:
        sidecar = path.with_name(path.name + ".verified.json").resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise problem(f"Missing or unsafe attestation for {path.name!r}.") from error
    if not sidecar.is_relative_to(workspace) or not sidecar.is_file():
        raise problem(f"Missing attestation for {path.name!r}.")
    try:
        report = json.loads(sidecar.read_bytes())
    except (ValueError, OSError) as error:
        raise problem(f"Invalid attestation for {path.name!r}.") from error
    digests = attested_digests(report, path, profile, tool)
    digest = digests.get(path.relative_to(workspace).as_posix(), digests.get(path.name, ""))
    if not isinstance(digest, str):
        raise problem(f"Invalid content digest for {path.name!r}.")
    algorithm, _, expected = digest.partition(":")
    if algorithm == "sha256":
        actual = hashlib.sha256(raw).hexdigest()
    elif algorithm == "blake3":
        from blake3 import blake3

        actual = blake3(raw).hexdigest()
    else:
        raise problem(f"No matching content digest for {path.name!r}.")
    if actual != expected:
        raise problem(f"Attestation digest differs for {path.name!r}.")


def attested_digests(report, path: Path, profile: str, tool: str) -> dict:
    if isinstance(report, dict):
        identity, extensions, digests = (
            report.get("tool"),
            report.get("extensions", {}),
            report.get("digests"),
        )
        if (
            isinstance(identity, dict)
            and isinstance(extensions, dict)
            and isinstance(digests, dict)
            and isinstance(identity.get("name"), str)
            and identity["name"].lower() == tool
            and report.get("passed") is True
            and report.get("stage") == "ok"
            and report.get("profile") == profile
            and extensions.get("mode") not in ("check", "prove")
            and extensions.get("core_conformance") != "partial"
        ):
            try:
                if not validate_report(report):
                    return digests
            except (AttributeError, KeyError, TypeError, ValueError):
                pass
    raise problem(f"Attestation for {path.name!r} is malformed, failing, or has the wrong profile.")


def check_topology(text: str, expected: set[tuple[str, str, frozenset[str]]]) -> None:
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("%%")
    ]
    if not lines or not re.fullmatch(r"flowchart (?:LR|RL|TB|TD|BT)", lines[0]):
        raise problem("Expected a directed Mermaid flowchart for Topology.")
    observed = set()
    for line in lines[1:]:
        if not (edge := EDGE.fullmatch(line)):
            raise problem(f"Invalid capability-labelled topology edge {line!r}.")
        origin, caps, target = edge.groups()
        item = origin, target, frozenset(caps.replace(" ", "").split(",")) - {"pure"}
        if item in observed:
            raise problem("Duplicate topology edge.")
        observed.add(item)
    if observed != expected:
        raise problem("Topology differs from closed-world dependency and capability edges.")
