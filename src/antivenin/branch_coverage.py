"""Measure conditional bytecode edges from checked example executions."""

import dis
import sys
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from types import CodeType, FrameType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .verification import CheckedModule


def branches(code: CodeType) -> dict[int, set[int]]:
    return {
        current.offset: {current.argval, following.offset}
        for current, following in pairwise(dis.get_instructions(code))
        if "JUMP" in current.opname and "_IF_" in current.opname and type(current.argval) is int
    }


def checked_codes(modules: list["CheckedModule"]):
    pending = list(modules)
    visited = set()
    while pending:
        module = pending.pop()
        if id(module) in visited:
            continue
        visited.add(id(module))
        pending.extend(module.children.values())
        pending.extend(module.linked_modules)
        if module.expected is None:
            yield module.path, module.code


class BranchCoverage:
    def __init__(self, modules: list["CheckedModule"]):
        self.expected: dict[int, dict[int, set[int]]] = {}
        self.specs: dict[int, Path] = {}
        self.by_object: dict[int, int] = {}
        equivalent: dict[tuple[Path, CodeType], int] = {}
        to_scan = list(checked_codes(modules))
        while to_scan:
            spec_path, code = to_scan.pop()
            if code.co_name == "__annotate__" or id(code) in self.by_object:
                continue
            key = (Path(code.co_filename).resolve(), code)
            if key not in equivalent:
                index = equivalent[key] = len(equivalent)
                self.expected[index] = branches(code)
                self.specs[index] = spec_path
            self.by_object[id(code)] = equivalent[key]
            to_scan.extend(
                (spec_path, item) for item in code.co_consts if isinstance(item, CodeType)
            )
        self.observed: set[tuple[int, int, int]] = set()

    def trace(self, frame: FrameType, event: str, arg):
        code = self.by_object.get(id(frame.f_code))
        if event != "call" or not (edges := self.expected.get(code)):
            return None
        frame.f_trace_lines = False
        frame.f_trace_opcodes = True
        previous = -1

        def observe(frame: FrameType, event: str, arg):
            nonlocal previous
            if event == "opcode":
                current = frame.f_lasti
                if current in edges.get(previous, ()):
                    self.observed.add((code, previous, current))
                previous = current
            return observe

        frame.f_trace = observe
        return observe

    @contextmanager
    def collecting(self):
        previous = sys.gettrace()
        sys.settrace(self.trace)
        try:
            yield
        finally:
            sys.settrace(previous)

    @property
    def total(self) -> int:
        return sum(len(targets) for edges in self.expected.values() for targets in edges.values())

    def uncovered_spec(self) -> Path | None:
        uncovered = [
            self.specs[index]
            for index, edges in self.expected.items()
            if any(
                (index, origin, target) not in self.observed
                for origin, targets in edges.items()
                for target in targets
            )
        ]
        return min(uncovered, key=str) if uncovered else None
