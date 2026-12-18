"""Language Server Protocol support for saved VerifiedMark pairs."""

import ast
import json
from dataclasses import replace
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlsplit
from urllib.request import url2pathname

from verifiedmark import parse_document

from . import __version__
from .discovery import SUFFIX
from .document import adapt
from .errors import VerificationError
from .manifests import workspace_root
from .solver import Solver, SolverInput
from .verification import parse_spec_file, run


def read_message(stream: BinaryIO) -> dict | None:
    length = None
    while line := stream.readline():
        if line in {b"\r\n", b"\n"}:
            if length is None:
                raise ValueError("Missing LSP Content-Length.")
            body = stream.read(length)
            if len(body) != length:
                raise ValueError("Truncated LSP message.")
            value = json.loads(body)
            if not isinstance(value, dict):
                raise ValueError("Expected an LSP request object.")
            return value
        name, _, raw = line.partition(b":")
        if name.lower() == b"content-length":
            if length is not None:
                raise ValueError("Duplicate LSP Content-Length.")
            length = int(raw)
            if length < 0:
                raise ValueError("Invalid LSP Content-Length.")
    return None


def write_message(stream: BinaryIO, value: dict) -> None:
    body = json.dumps(value, sort_keys=True).encode("utf-8")
    stream.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii"))
    stream.write(body)
    stream.flush()


def spec_for(path: Path) -> Path | None:
    if path.name.endswith(SUFFIX):
        return path
    if path.suffix == ".py":
        return path.with_suffix(SUFFIX)
    return None


def position(line: int, character: int = 0) -> dict:
    return {"line": line, "character": character}


class Editor:
    def __init__(self, root: Path, sink: BinaryIO, z3: SolverInput):
        self.root = root
        self.sink = sink
        self.z3 = replace(z3, cache=None, cache_scope="") if isinstance(z3, Solver) else z3
        self.diagnostics: dict[Path, dict[Path, list[dict]]] = {}
        self.documents: dict[Path, str] = {}
        self.shutdown = False

    def local_file(self, uri: str) -> Path | None:
        try:
            url = urlsplit(uri)
            if url.scheme != "file" or url.netloc not in {"", "localhost"}:
                return None
            path = Path(url2pathname(url.path)).resolve()
        except (OSError, RuntimeError, ValueError):
            return None
        return path if path.is_relative_to(self.root) else None

    def dispatch(self, method: str, params: dict) -> dict | None:
        if method == "initialize":
            return {
                "capabilities": {
                    "textDocumentSync": {"openClose": True, "change": 1, "save": True},
                    "hoverProvider": True,
                },
                "serverInfo": {"name": "antivenin", "version": __version__},
            }
        if method == "shutdown":
            self.shutdown = True
            return None
        document = params.get("textDocument", {})
        if isinstance(document, dict) and isinstance(uri := document.get("uri"), str):
            path = self.local_file(uri)
            if path is not None:
                return self.document_event(method, path, document, params)
        return None

    def document_event(self, method: str, path: Path, document: dict, params: dict) -> dict | None:
        if spec_for(path) is None:
            return None
        match method:
            case "textDocument/didOpen":
                self.documents[path] = document.get("text", "")
                self.publish(path)
            case "textDocument/didChange":
                changes = params.get("contentChanges", [])
                if (
                    isinstance(changes, list)
                    and changes
                    and isinstance(changes[-1], dict)
                    and isinstance(changes[-1].get("text"), str)
                ):
                    self.documents[path] = changes[-1]["text"]
            case "textDocument/didSave":
                self.documents.pop(path, None)
                self.publish(path)
            case "textDocument/didClose":
                self.documents.pop(path, None)
            case "textDocument/hover":
                point = params.get("position", {})
                if isinstance(point, dict):
                    return self.hover(path, point.get("line"))
        return None

    def hover(self, path: Path, line: object) -> dict | None:
        spec = self.local_spec(path)
        if spec is None or type(line) is not int or line < 0:
            return None
        document = self.hover_document(spec)
        if document is None:
            return None
        if path == spec:
            candidates = [function for function in document.functions if function.line <= line + 1]
            function = candidates[-1] if candidates else None
        else:
            try:
                content = (
                    self.documents[path]
                    if path in self.documents
                    else path.read_text(encoding="utf-8")
                )
                syntax = ast.parse(content)
            except (OSError, SyntaxError, UnicodeError):
                return None
            name = next(
                (
                    node.name
                    for node in syntax.body
                    if isinstance(node, ast.FunctionDef)
                    and node.lineno <= line + 1 <= (node.end_lineno or node.lineno)
                ),
                None,
            )
            function = next((item for item in document.functions if item.name == name), None)
        if function is None:
            return None
        clauses = []
        for clause in function.contracts:
            label = (
                f"When `{clause.condition}`, returns"
                if clause.condition
                else clause.kind.capitalize()
            )
            clauses.append(f"- {label} `{clause.expression}`")
        markdown = "\n\n".join([f"**{function.name}**", "\n".join(clauses)])
        return {"contents": {"kind": "markdown", "value": markdown}}

    def hover_document(self, spec: Path):
        if spec in self.documents:
            try:
                adapted, _ = adapt(self.documents[spec])
                return parse_document(adapted, spec_path=str(spec)).spec
            except VerificationError:
                return None
        if spec.is_file():
            parsed, _, _ = parse_spec_file(spec)
            if parsed:
                return parsed.document
        return None

    def local_spec(self, path: Path) -> Path | None:
        spec = spec_for(path)
        try:
            return spec if spec is not None and spec.resolve().is_relative_to(self.root) else None
        except (OSError, RuntimeError):
            return None

    def publish(self, path: Path) -> None:
        spec = self.local_spec(path)
        if spec is None:
            return
        targets = {spec, spec.with_name(spec.name.removesuffix(".v.md"))}
        affected = {
            spec,
            *(owner for owner, prior in self.diagnostics.items() if not targets.isdisjoint(prior)),
        }
        for owner in sorted(affected):
            prior = self.diagnostics.get(owner, {})
            current = self.verify_document(owner)
            self.diagnostics[owner] = current
            targets.update(prior)
            targets.update(current)
        for target in sorted(targets):
            items = [
                item for result in self.diagnostics.values() for item in result.get(target, [])
            ]
            write_message(
                self.sink,
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/publishDiagnostics",
                    "params": {"uri": target.as_uri(), "diagnostics": items},
                },
            )

    def verify_document(self, spec: Path) -> dict[Path, list[dict]]:
        if self.local_spec(spec) is None or not spec.is_file():
            return {}
        current: dict[Path, list[dict]] = {}
        report = run([spec], proof=True, z3=self.z3)
        for diagnostic in report["diagnostics"]:
            source = Path(diagnostic.get("file") or diagnostic.get("spec") or spec).resolve()
            if source.is_relative_to(self.root):
                current.setdefault(source, []).append(editor_diagnostic(diagnostic))
        return current


def editor_diagnostic(diagnostic: dict) -> dict:
    line = max(0, diagnostic.get("line", 1) - 1)
    col = max(0, diagnostic.get("column", 1) - 1)
    end_line = max(line, diagnostic.get("end_line", line + 1) - 1)
    end_col = max(0, diagnostic.get("end_column", col + 2) - 1)
    message = diagnostic["message"]
    if witness := diagnostic.get("witness"):
        message += "\nCounterexample: " + json.dumps(witness, sort_keys=True)
    return {
        "range": {"start": position(line, col), "end": position(end_line, end_col)},
        "severity": 1 if diagnostic["severity"] == "error" else 2,
        "source": "Antivenin",
        "message": message,
    }


def serve_editor(stdin: BinaryIO, stdout: BinaryIO, *, z3: SolverInput) -> int:
    root = workspace_root(Path.cwd() / "_editor.py.v.md").resolve()
    editor = Editor(root, stdout, z3)
    while (message := read_message(stdin)) is not None:
        method = message.get("method")
        if method == "exit":
            return 0 if editor.shutdown else 1
        params = message.get("params", {})
        if not isinstance(method, str) or not isinstance(params, dict):
            if "id" in message:
                write_message(
                    stdout,
                    {
                        "jsonrpc": "2.0",
                        "id": message["id"],
                        "error": {
                            "code": -32602,
                            "message": "Expected a method and object params.",
                        },
                    },
                )
            continue
        result = editor.dispatch(method, params)
        if "id" in message:
            write_message(stdout, {"jsonrpc": "2.0", "id": message["id"], "result": result})
    return 0
