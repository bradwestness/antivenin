"""Adapt Python headings to the upstream Core parser, retaining call semantics."""

from dataclasses import dataclass, field
from inspect import Signature

from verifiedmark import SpecDocument, SpecFunction
from verifiedmark.syntax import detect_fence_open, parse_contract_bullet, unwrap_backticks

from .errors import VerificationError
from .signature import core_heading, heading_signature


@dataclass(frozen=True)
class FunctionSpec:
    function: SpecFunction
    signature: Signature
    example_lines: list[int]


@dataclass
class MarkdownAdapter:
    section: str = ""
    fence: tuple[str, int] | None = None
    signatures: dict[int, Signature] = field(default_factory=dict)
    tables: dict[int, list[int]] = field(default_factory=dict)
    function_line: int | None = None
    table_line: int | None = None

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
        if content.startswith("## "):
            self.section = content[3:].strip().lower()
            self.function_line = None
            if self.section not in {"behavior", "limits", "permissions"}:
                raise VerificationError(
                    f"Section {content!r} is outside the draft Python profile.",
                    stage="parse",
                    line=line,
                )
        if self.section == "behavior":
            return self.behavior(content, raw, line)
        return raw

    def behavior(self, content: str, raw: str, line: int) -> str:
        if content.startswith("|"):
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
            self.signatures[line] = signature
            return core_heading(name, signature)
        if content.startswith("#### "):
            raise VerificationError(
                f"Subsection {content!r} is outside the draft Python profile.",
                stage="parse",
                line=line,
            )
        if content.startswith("- "):
            self.validate_bullet(content[2:].strip(), line)
        return raw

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


def functions_in(doc: SpecDocument, adapter: MarkdownAdapter) -> list[FunctionSpec]:
    if doc.document_kind != "behavior" or not doc.functions:
        raise VerificationError("Expected a nonempty ## Behavior section.", stage="parse")
    if (
        doc.permissions.mode != "only"
        or doc.permissions.capabilities != ["pure"]
        or doc.permissions.denied
    ):
        raise VerificationError(
            "The draft profile requires '- Only: `pure`'.", stage="capabilities"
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
        if not any(clause.kind != "given" for clause in fn.contracts):
            raise VerificationError(
                "Expected a Returns or When clause.", stage="parse", line=fn.line
            )
        table_lines = adapter.tables.get(fn.line, [])
        if table_lines and (fn.examples is None or len(table_lines) < 3):
            raise VerificationError(
                "Expected an example table with at least one row.", stage="parse", line=fn.line
            )
        result.append(FunctionSpec(fn, adapter.signatures[fn.line], table_lines[2:]))
    return result
