"""Adapt Python headings to the upstream Core parser, retaining call semantics."""

from dataclasses import dataclass, field
from inspect import Signature
from types import NoneType

from verifiedmark import SpecDocument, SpecFunction
from verifiedmark.syntax import detect_fence_open, parse_contract_bullet, unwrap_backticks

from .errors import VerificationError
from .signature import core_heading, heading_signature, ports_for


@dataclass(frozen=True)
class FunctionSpec:
    function: SpecFunction
    signature: Signature
    example_lines: list[int]
    scenario_lines: list[list[int]]
    case_lines: list[int]
    fuzz_lines: list[int]
    simulate_lines: list[int]


@dataclass
class MarkdownAdapter:
    section: str = ""
    sections: set[str] = field(default_factory=set)
    fence: tuple[str, int] | None = None
    signatures: dict[int, Signature] = field(default_factory=dict)
    tables: dict[int, list[int]] = field(default_factory=dict)
    scenarios: dict[int, list[list[int]]] = field(default_factory=dict)
    cases: dict[int, list[int]] = field(default_factory=dict)
    fuzz: dict[int, list[int]] = field(default_factory=dict)
    simulate: dict[int, list[int]] = field(default_factory=dict)
    function_line: int | None = None
    table_line: int | None = None
    scenario: list[int] | None = None
    case_keys: set[str] | None = None
    fuzz_active: bool = False
    simulate_active: bool = False

    def process(self, raw: str, line: int) -> str:
        content = raw.strip()
        if self.fence is not None:
            char, length = self.fence
            if len(content) >= length and set(content) == {char}:
                self.fence = None
            return raw
        if opening := detect_fence_open(content):
            self.fence = opening[:2]
            self.table_line = None
            return raw
        if content.startswith("# "):
            self.section = ""
            self.function_line = None
            self.scenario = None
            self.case_keys = None
            self.fuzz_active = False
            self.simulate_active = False
        if content.startswith("## "):
            self.section = content[3:].strip().lower()
            self.sections.add(self.section)
            self.function_line = None
            self.scenario = None
            self.case_keys = None
            self.fuzz_active = False
            self.simulate_active = False
            if self.section not in {
                "behavior",
                "tests",
                "expect failure",
                "limits",
                "permissions",
                "constants",
                "interface",
                "implements",
            }:
                raise VerificationError(
                    f"Section {content!r} is outside the draft Python profile.",
                    stage="parse",
                    line=line,
                )
        if self.section in {"behavior", "tests", "interface"}:
            return self.behavior(content, raw, line)
        return raw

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
            self.signatures[line] = signature
            return core_heading(name, signature)
        if content.startswith("#### "):
            self.start_subsection(content, line)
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
        if (
            heading.startswith(("#### Simulate ", "#### Simulate("))
            and self.function_line is not None
        ):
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

    def case_bullet(self, content: str, line: int) -> None:
        key, separator, _ = content.partition(":")
        key = unwrap_backticks(key) or key.strip()
        assert self.case_keys is not None
        if not separator or not key or key in self.case_keys:
            raise VerificationError("Expected a unique Case binding.", stage="parse", line=line)
        self.case_keys.add(key)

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
        if parse_contract_bullet(body, line) is None:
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
        if capabilities and capabilities <= {"clock", "db", "rng"}:
            return capabilities
    raise VerificationError(
        "Use Only: pure, or an Only list of clock, db, and rng.", stage="capabilities"
    )


def functions_in(doc: SpecDocument, adapter: MarkdownAdapter) -> list[FunctionSpec]:
    if doc.document_kind not in {"behavior", "tests", "interface"} or not doc.functions:
        raise VerificationError(
            "Expected a nonempty ## Behavior, ## Interface, or ## Tests section.", stage="parse"
        )
    capabilities = declared_capabilities(doc)
    if doc.expect_failure and doc.document_kind != "tests":
        raise VerificationError("Put Expect Failure in a dedicated test spec.", stage="parse")
    if capabilities and doc.document_kind == "tests":
        raise VerificationError(
            "Native test suites in the draft profile must be pure.", stage="capabilities"
        )
    if doc.limits.overflow != "unbounded" or doc.limits.directives:
        raise VerificationError(
            "The draft profile supports unbounded integer arithmetic.", stage="parse"
        )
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
        )
        if doc.document_kind == "tests":
            verify_native_test(spec)
        elif doc.document_kind == "interface":
            verify_interface(spec)
        else:
            verify_function_profile(spec, capabilities)
        result.append(spec)
    return result


def verify_interface(spec: FunctionSpec) -> None:
    fn = spec.function
    if (
        ports_for(spec.signature)
        or fn.examples
        or fn.cases
        or fn.scenarios
        or fn.fuzz
        or fn.simulate
    ):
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
    if effects:
        if fn.contracts or fn.examples or fn.cases or fn.fuzz or not (fn.scenarios or fn.simulate):
            raise VerificationError(
                "Functions with capability ports require scenarios only.",
                stage="parse",
                line=fn.line,
            )
    elif fn.scenarios or not any(clause.kind != "given" for clause in fn.contracts):
        raise VerificationError(
            "Pure functions require a Returns or When clause and use example tables.",
            stage="parse",
            line=fn.line,
        )
