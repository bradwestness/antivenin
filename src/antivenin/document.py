"""Adapt Python headings to the upstream Core parser, retaining call semantics."""

import re
from dataclasses import dataclass, field
from inspect import Parameter, Signature
from types import NoneType

from verifiedmark import SpecDocument, SpecFunction
from verifiedmark.parser import CORE_CAPABILITIES
from verifiedmark.syntax import (
    detect_fence_open,
    parse_binding_bullet,
    parse_contract_bullet,
    parse_unchecked_bullet,
    unwrap_backticks,
)

from .arithmetic import accepts_value
from .errors import VerificationError
from .fuzz_generators import fuzz_heading, validate_simulation_heading
from .signature import core_heading, heading_signature, ports_for

MODULE_ID = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*")


@dataclass(frozen=True)
class FunctionSpec:
    function: SpecFunction
    signature: Signature
    example_lines: list[int]
    scenario_lines: list[list[int]]
    case_lines: list[int]
    fuzz_lines: list[int]
    simulate_lines: list[int]
    overflow: str = "unbounded"
    fenced_cases: dict[int, set[str]] = field(default_factory=dict)


@dataclass
class SequenceSource:
    label: str
    line: int
    seed: int | None = None
    diagram: list[str] = field(default_factory=list)
    seen_fence: bool = False

    def directive(self, content: str, line: int) -> None:
        name, separator, payload = content[2:].partition(":")
        value = unwrap_backticks(payload.strip()) or payload.strip()
        if name.lower() != "seed" or not separator or self.seed is not None or self.seen_fence:
            raise VerificationError(
                "Expected one Seed directive before the sequence.", stage="parse", line=line
            )
        if (
            not value.isascii()
            or not value.isdecimal()
            or len(value) > 19
            or int(value) > 2**63 - 1
        ):
            raise VerificationError(
                "Expected a nonnegative 64-bit sequence seed.", stage="parse", line=line
            )
        self.seed = int(value)


@dataclass
class MarkdownAdapter:
    section: str = ""
    sections: set[str] = field(default_factory=set)
    fence: tuple[str, int] | None = None
    signatures: dict[int, Signature] = field(default_factory=dict)
    tables: dict[int, list[int]] = field(default_factory=dict)
    scenarios: dict[int, list[list[int]]] = field(default_factory=dict)
    cases: dict[int, list[int]] = field(default_factory=dict)
    fenced_cases: dict[int, set[str]] = field(default_factory=dict)
    fuzz: dict[int, list[int]] = field(default_factory=dict)
    generators: dict[int, dict[str, str]] = field(default_factory=dict)
    simulate: dict[int, list[int]] = field(default_factory=dict)
    function_line: int | None = None
    table_line: int | None = None
    scenario: list[int] | None = None
    case_keys: set[str] | None = None
    fuzz_active: bool = False
    simulate_active: bool = False
    explicit_overflow: bool = False
    sequences: list[SequenceSource] = field(default_factory=list)
    sequence: SequenceSource | None = None
    state_machines: list[int] = field(default_factory=list)
    state_machine_active: bool = False
    state_machine_fenced: bool = False
    state_directives: set[str] = field(default_factory=set)
    expectation_directives: set[str] = field(default_factory=set)
    topology_fence: bool = False

    def process(self, raw: str, line: int) -> str:
        content = raw.strip()
        if self.fence is not None:
            char, length = self.fence
            if len(content) >= length and set(content) == {char}:
                self.fence = None
            elif self.sequence is not None:
                self.sequence.diagram.append(raw)
            return raw
        if opening := detect_fence_open(content):
            self.open_diagram_fence(opening[2], line)
            if self.state_machine_active and opening[2].lower().split() == ["mermaid"]:
                self.state_machine_fenced = True
            self.fence = opening[:2]
            self.table_line = None
            return raw
        if content.startswith(("# ", "## ")):
            self.begin_section(content, line)
        if self.sequence is not None or self.state_machine_active:
            return self.diagram_line(content, raw, line)
        if self.section in {"behavior", "tests", "interface"}:
            return self.behavior(content, raw, line)
        if content.startswith("- "):
            self.validate_top_directive(content, line)
        return raw

    def validate_top_directive(self, content: str, line: int) -> None:
        key, separator, value = content[2:].partition(":")
        key = key.strip().lower()
        if self.section == "limits":
            if not separator or key != "overflow":
                raise VerificationError("Unknown limit directive.", stage="parse", line=line)
            self.explicit_overflow = True
        elif self.section == "permissions":
            if not separator or key not in {"only", "allow", "deny"} or not value.strip():
                raise VerificationError("Malformed permission directive.", stage="parse", line=line)
        elif self.section == "expect failure":
            if (
                not value.strip()
                or key not in {"stage", "contains"}
                or key in self.expectation_directives
            ):
                raise VerificationError(
                    "Invalid or duplicate failure expectation.", stage="parse", line=line
                )
            self.expectation_directives.add(key)
        elif self.section == "bindings" and parse_binding_bullet(content, line) is None:
            raise VerificationError("Malformed binding directive.", stage="parse", line=line)

    def diagram_line(self, content: str, raw: str, line: int) -> str:
        if not content.startswith("- "):
            if content.startswith(("### ", "#### ")):
                return self.behavior(content, raw, line)
            return raw
        if self.sequence is not None:
            self.sequence.directive(content, line)
            return ""
        self.state_directive(content[2:].strip(), line)
        return raw

    @staticmethod
    def validate_module_title(title: str, line: int) -> None:
        parts = title.split()
        if not parts or MODULE_ID.fullmatch(parts[0]) is None:
            raise VerificationError("Invalid specification module path.", stage="parse", line=line)

    def begin_section(self, heading: str, line: int) -> None:
        if heading.startswith("# "):
            self.validate_module_title(heading[2:], line)
        self.function_line = None
        self.scenario = None
        self.case_keys = None
        self.fuzz_active = False
        self.simulate_active = False
        self.sequence = None
        self.state_machine_active = False
        self.state_machine_fenced = False
        self.state_directives.clear()
        self.section = heading[3:].strip().lower() if heading.startswith("## ") else ""
        if not self.section:
            return
        self.sections.add(self.section)
        if self.section == "sequence" or self.section.startswith("sequence:"):
            _, _, label = heading.partition(":")
            self.begin_sequence(label.strip(), line)
        elif self.section == "state machine":
            self.state_machines.append(line)
            self.state_machine_active = True
        elif self.section not in {
            "behavior",
            "tests",
            "expect failure",
            "limits",
            "permissions",
            "constants",
            "invariants",
            "interface",
            "implements",
            "imports",
            "bindings",
            "topology",
        }:
            raise VerificationError(
                f"Section {heading!r} is unsupported by the Python profile.",
                stage="parse",
                line=line,
            )

    def begin_sequence(self, label: str, line: int) -> None:
        self.sequence = SequenceSource(label or "Sequence", line)
        self.sequences.append(self.sequence)

    def open_diagram_fence(self, info: str, line: int) -> None:
        mermaid = info.lower().split() == ["mermaid"]
        if self.section == "topology":
            if self.topology_fence or not mermaid:
                raise VerificationError(
                    "Expected one Mermaid topology fence.", stage="parse", line=line
                )
            self.topology_fence = True
        if self.sequence is not None:
            if self.sequence.seen_fence or not mermaid:
                raise VerificationError(
                    "Expected one Mermaid sequence fence.", stage="parse", line=line
                )
            self.sequence.seen_fence = True

    def behavior(self, content: str, raw: str, line: int) -> str:
        if content.startswith("|"):
            if (
                self.scenario is not None
                or self.case_keys is not None
                or self.fuzz_active
                or self.simulate_active
            ):
                raise VerificationError(
                    "Example tables must precede executable subsections.", stage="parse", line=line
                )
            self.record_table_line(line)
            return raw
        self.table_line = None
        if content.startswith("### "):
            signature_text = unwrap_backticks(content[4:])
            if signature_text is None:
                raise VerificationError(
                    "Expected a backticked Python signature.", stage="parse", line=line
                )
            name, signature = heading_signature(signature_text, line)
            self.function_line = line
            self.scenario = None
            self.case_keys = None
            self.fuzz_active = False
            self.simulate_active = False
            self.sequence = None
            self.state_machine_active = False
            self.signatures[line] = signature
            return core_heading(name, signature)
        if content.startswith("#### "):
            self.start_subsection(content, line)
            if self.fuzz_active:
                projected, self.generators[line] = fuzz_heading(content[5:], line)
                return projected
        elif content.startswith("- "):
            self.behavior_bullet(content[2:].strip(), line)
        return raw

    def behavior_bullet(self, body: str, line: int) -> None:
        if self.scenario is not None:
            self.scenario_bullet(body, line)
        elif self.case_keys is not None:
            self.case_bullet(body, line)
        elif self.fuzz_active:
            if unwrap_backticks(body) is None:
                raise VerificationError(
                    "Fuzz properties must be backtick-delimited.", stage="parse", line=line
                )
        elif self.simulate_active:
            payload = body.removeprefix("Given ")
            if unwrap_backticks(payload) is None:
                raise VerificationError(
                    "Expected a Simulate property or Given clause.", stage="parse", line=line
                )
        else:
            self.validate_bullet(body, line)

    def start_subsection(self, heading: str, line: int) -> None:
        name, _, label = heading.partition(":")
        self.scenario = None
        self.case_keys = None
        self.fuzz_active = False
        self.simulate_active = False
        self.sequence = None
        self.state_machine_active = False
        self.state_machine_fenced = False
        self.state_directives.clear()
        if heading == "#### State Machine" and self.function_line is not None:
            self.state_machines.append(line)
            self.state_machine_active = True
            return
        if name == "#### Sequence" and self.function_line is not None:
            self.begin_sequence(label.strip(), line)
            return
        if (
            heading.startswith(("#### Simulate ", "#### Simulate("))
            and self.function_line is not None
        ):
            validate_simulation_heading(heading[5:], line)
            self.simulate_active = True
            self.simulate.setdefault(self.function_line, []).append(line)
            return
        if heading.startswith(("#### Fuzz ", "#### Fuzz(")) and self.function_line is not None:
            self.fuzz_active = True
            self.fuzz.setdefault(self.function_line, []).append(line)
            return
        if self.function_line is None or not label.strip():
            raise VerificationError(
                f"Unsupported subsection {heading!r}.", stage="parse", line=line
            )
        if name == "#### Scenario":
            self.scenario = [line]
            self.scenarios.setdefault(self.function_line, []).append(self.scenario)
        elif name == "#### Case":
            self.case_keys = set()
            self.cases.setdefault(self.function_line, []).append(line)
        else:
            raise VerificationError(
                f"Unsupported subsection {heading!r}.", stage="parse", line=line
            )

    def state_directive(self, content: str, line: int) -> None:
        name, _, value = content.partition(":")
        key = name.strip().lower()
        allowed = {"terminal check", "accepted", "rejected"}
        if self.section == "state machine":
            allowed.add("verify")
        if (
            self.state_machine_fenced
            or key not in allowed
            or key in self.state_directives
            or not value.strip()
        ):
            raise VerificationError(
                "State machine directives must be recognized, unique, and precede the diagram.",
                stage="parse",
                line=line,
            )
        self.state_directives.add(key)

    def case_bullet(self, content: str, line: int) -> None:
        key, separator, payload = content.partition(":")
        key = unwrap_backticks(key) or key.strip()
        assert self.case_keys is not None
        if not separator or not key or key in self.case_keys:
            raise VerificationError("Expected a unique Case binding.", stage="parse", line=line)
        self.case_keys.add(key)
        if not payload.strip():
            case_line = self.cases[self.function_line][-1]
            self.fenced_cases.setdefault(case_line, set()).add(key)

    def scenario_bullet(self, body: str, line: int) -> None:
        action, _, expression = body.partition(" ")
        if action not in {"Given", "When", "Then"} or unwrap_backticks(expression) is None:
            raise VerificationError(
                "Expected Given, When, or Then with a backticked scenario clause.",
                stage="parse",
                line=line,
            )
        assert self.scenario is not None
        self.scenario.append(line)

    def record_table_line(self, line: int) -> None:
        if self.function_line is None:
            raise VerificationError(
                "Example table requires a function heading.", stage="parse", line=line
            )
        if self.table_line is None and self.function_line in self.tables:
            raise VerificationError(
                "Only one example table is supported per function.", stage="parse", line=line
            )
        self.tables.setdefault(self.function_line, []).append(line)
        self.table_line = line

    def validate_bullet(self, body: str, line: int) -> None:
        if self.function_line is None:
            raise VerificationError(
                "Behavior bullet requires a function heading.", stage="parse", line=line
            )
        if body.startswith("Param ") and ":" in body:
            return
        reason, err = parse_unchecked_bullet(body)
        if err is not None:
            raise VerificationError(err, stage="parse", line=line)
        if reason is None and parse_contract_bullet(body, line) is None:
            raise VerificationError(
                "Expected a Given, When, or Returns clause.", stage="parse", line=line
            )


def adapt(text: str) -> tuple[str, MarkdownAdapter]:
    adapter = MarkdownAdapter()
    lines = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(adapter.process(raw, line) for line, raw in enumerate(lines, 1)), adapter


def declared_capabilities(doc: SpecDocument) -> set[str]:
    capabilities = set(doc.permissions.capabilities)
    if doc.permissions.mode == "only" and not doc.permissions.denied:
        if capabilities == {"pure"}:
            return set()
        if capabilities and capabilities <= CORE_CAPABILITIES:
            return capabilities
    raise VerificationError("Use an explicit Core capability allowlist.", stage="capabilities")


def functions_in(doc: SpecDocument, adapter: MarkdownAdapter) -> list[FunctionSpec]:
    if doc.document_kind not in {"behavior", "tests", "interface"} or not doc.functions:
        raise VerificationError(
            "Expected a nonempty ## Behavior, ## Interface, or ## Tests section.", stage="parse"
        )
    if doc.limits.directives:
        raise VerificationError("Unknown Python limit directive.", stage="parse")
    seen = set()
    result = []
    for fn in doc.functions:
        if fn.name in seen:
            raise VerificationError(f"Duplicate function {fn.name!r}.", stage="parse", line=fn.line)
        seen.add(fn.name)
        table_lines = adapter.tables.get(fn.line, [])
        if table_lines and (fn.examples is None or len(table_lines) < 3):
            raise VerificationError(
                "Expected an example table with at least one row.", stage="parse", line=fn.line
            )
        spec = FunctionSpec(
            fn,
            adapter.signatures[fn.line],
            table_lines[2:],
            adapter.scenarios.get(fn.line, []),
            adapter.cases.get(fn.line, []),
            adapter.fuzz.get(fn.line, []),
            adapter.simulate.get(fn.line, []),
            doc.limits.overflow,
            {
                line: adapter.fenced_cases[line]
                for line in adapter.cases.get(fn.line, [])
                if line in adapter.fenced_cases
            },
        )
        restore_generators(spec, adapter.generators)
        validate_defaults(spec)
        if doc.document_kind == "tests":
            verify_native_test(spec)
        elif doc.document_kind == "interface":
            verify_interface(spec)
        result.append(spec)
    return result


def restore_generators(spec: FunctionSpec, generators: dict[int, dict[str, str]]) -> None:
    for fuzz, line in zip(spec.function.fuzz, spec.fuzz_lines, strict=True):
        fuzz.generators.update(generators[line])


def validate_defaults(spec: FunctionSpec) -> None:
    for param in spec.signature.parameters.values():
        if param.default is not Parameter.empty and not accepts_value(
            param.annotation, spec.overflow, param.default
        ):
            raise VerificationError(
                f"Default for {param.name!r} is outside its arithmetic domain.",
                stage="parse",
                line=spec.function.line,
            )


def verify_interface(spec: FunctionSpec) -> None:
    fn = spec.function
    if fn.examples or fn.cases or fn.scenarios or fn.fuzz or fn.simulate:
        raise VerificationError(
            "Interface functions have signatures and contracts only.", stage="parse", line=fn.line
        )


def verify_native_test(spec: FunctionSpec) -> None:
    fn = spec.function
    if spec.signature.parameters or spec.signature.return_annotation not in {bool, NoneType}:
        raise VerificationError(
            "Native tests require zero arguments and a bool or None return.",
            stage="parse",
            line=fn.line,
        )
    if fn.contracts or fn.examples or fn.scenarios or fn.cases or fn.fuzz or fn.simulate:
        raise VerificationError(
            "Native test headings declare standalone calls.", stage="parse", line=fn.line
        )


def verify_function_profile(spec: FunctionSpec, capabilities: set[str]) -> None:
    fn = spec.function
    effects = {port.capability for port in ports_for(spec.signature).values()}
    if effects - capabilities:
        raise VerificationError(
            f"Undeclared capabilities {sorted(effects - capabilities)}.",
            stage="capabilities",
            line=fn.line,
        )
