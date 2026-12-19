"""Link resolved local and foreign dependencies into modular imports and sequence targets."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from .attestations import foreign_exports, foreign_import_sources
from .constants import constants_for
from .dependencies import Dependencies, Dependency
from .document import functions_in
from .errors import VerificationError
from .examples import FixtureData
from .interaction import SequenceTarget
from .modular import Callee
from .records import Records
from .refinement import Interface, bound_exports, compile_interface
from .value_types import NamedType, Value

if TYPE_CHECKING:
    from .verification import CheckedModule


@dataclass(frozen=True)
class LinkedDependencies:
    children: dict[str, CheckedModule]
    linked: list[CheckedModule]
    imports: dict[str, dict[str, Callee]]
    sources: dict[str, set[str]]
    foreign: frozenset[str]
    sequence_targets: tuple[SequenceTarget, ...]
    foreign_runtimes: dict[str, dict[str, Callable]] = field(default_factory=dict)


def collect_records(modules) -> Records:
    records: Records = {}
    for module in modules:
        for kind, definition in module.records.items():
            if kind in records and records[kind] != definition:
                raise VerificationError(
                    f"Conflicting imported record {kind.name!r}.", stage="dependencies"
                )
            records[kind] = definition
    return records


def dependency_interface(
    abstract: Dependency, records: Records, target: str | None = None
) -> Interface:
    assert abstract.markdown is not None
    return compile_interface(
        abstract.path,
        abstract.document,
        abstract.markdown,
        records,
        target=NamedType(target) if target else None,
    )


def binding_overlays(path: Path, graph: Dependencies, records: Records) -> list[Interface]:
    overlays = []
    for abstract, concrete in graph.bindings.values():
        if concrete.path == path.resolve():
            target = graph.binding_types[abstract.path]
            overlays.append(dependency_interface(abstract, records, target))
    return overlays


def link_dependencies(
    path: Path,
    graph: Dependencies,
    entry: bool,
    check_module_fn: Callable,
    local_constants: dict[str, Value] | None = None,
) -> LinkedDependencies:
    children: dict[str, CheckedModule] = {}
    linked: dict[Path, CheckedModule] = {}
    imports: dict[str, dict[str, Callee]] = {}
    sources: dict[str, set[str]] = {}
    foreign: set[str] = set()
    foreign_runtimes: dict[str, dict[str, Callable]] = {}
    seq_targets: list[SequenceTarget] = []
    constants = local_constants or {}
    for alias, link in graph.links.get(path.resolve(), {}).items():
        target = link.artifact
        if target.markdown is None:
            imports[alias] = foreign_exports(target.document)
            sources[alias] = foreign_import_sources(target.path, graph.root, alias)
            foreign.add(alias)
            if target.foreign_runtime is not None:
                foreign_runtimes[alias] = target.foreign_runtime
                seq_targets.append(
                    SequenceTarget(
                        link.contract.document.name,
                        alias,
                        target.foreign_specs,
                        FixtureData(target.path, constants_for(target.document)),
                        False,
                    )
                )
            else:
                seq_targets.append(
                    SequenceTarget(
                        link.contract.document.name, alias, {}, FixtureData(target.path, {}), True
                    )
                )
            continue
        checked = linked.get(target.path) or check_linked_module(target, graph, check_module_fn)
        linked[target.path] = checked
        children[alias] = checked
        names = {fn.name for fn in link.contract.document.functions}
        imports[alias] = _resolved_exports(graph, link.contract, checked, names)
        sources[alias] = _local_sources(path, target.path, graph.root)
        target_specs = {
            spec.function.name: spec
            for spec in functions_in(target.document, target.markdown)
            if spec.function.name in names
        }
        merged_constants = {**constants_for(target.document), **constants}
        seq_targets.append(
            SequenceTarget(
                link.contract.document.name,
                alias,
                target_specs,
                FixtureData(path, merged_constants, checked.records),
            )
        )
    if entry:
        for _, target in graph.bindings.values():
            if target.path != path.resolve() and target.path not in linked:
                linked[target.path] = check_linked_module(target, graph, check_module_fn)
    return LinkedDependencies(
        children,
        list(linked.values()),
        imports,
        sources,
        frozenset(foreign),
        tuple(seq_targets),
        foreign_runtimes,
    )


def _resolved_exports(
    graph: Dependencies, contract: Dependency, checked: CheckedModule, names: set[str]
) -> dict[str, Callee]:
    if kind := graph.binding_types.get(contract.path):
        return checked.named_exports.get((contract.document.name, kind), {})
    selected = {name: member for name, member in checked.exports.items() if name in names}
    if contract.document.document_kind == "interface":
        return bound_exports(selected, dependency_interface(contract, checked.records))
    return selected


def _local_sources(owner: Path, target: Path, root: Path) -> set[str]:
    dotted = ".".join(target.relative_to(root).as_posix().removesuffix(".py.v.md").split("/"))
    bare = target.name.removesuffix(".py.v.md")
    return {dotted, bare, "." + bare} if target.parent == owner.resolve().parent else {dotted}


def check_linked_module(
    target: Dependency, graph: Dependencies, check_module_fn: Callable
) -> CheckedModule:
    if cached := graph.checked.get(target.path):
        return cached
    checked, issues = check_module_fn(target.path, target.document, target.markdown, graph)
    if issues or checked is None:
        detail = issues[0].message if issues else "Missing checked Python module."
        raise VerificationError(
            f"Dependency {target.document.name!r}: {detail}", stage="dependencies"
        )
    checked = replace(checked, digest=target.digest)
    graph.checked[target.path] = checked
    return checked
