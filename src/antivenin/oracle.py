"""VerifiedMark Oracle tools over newline-delimited MCP stdio."""

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from verifiedmark import AST_SCHEMA_VERSION, Diagnostic, parse_document

from . import PROFILE, __version__
from .discovery import SUFFIX, discover
from .document import adapt, functions_in
from .errors import VerificationError
from .manifests import workspace_root
from .preflight import validate_executable_syntax
from .solver import Solver, SolverInput
from .verification import parse_spec_file, run

PROTOCOL = "2025-11-25"
HANDSHAKES = {"2024-11-05", "2025-03-26", "2025-06-18", PROTOCOL}
TEXT = {"type": "string", "minLength": 1}
BOOL = {"type": "boolean"}
GUIDE = {
    "spec": (
        "Pair an ordinary Python module with an adjacent `module.py.v.md`. "
        "Declare `## Permissions` and one `## Behavior` heading per public function. "
        "Include exact supported Python types, parameter kinds, and literal defaults."
    ),
    "contracts": (
        "Use `Given` to constrain the input domain. `Returns` and `When … returns` "
        "state postconditions under those assumptions. Give each example table a "
        "`returns` column, and leave a cell blank to exercise a declared default."
    ),
    "workflow": (
        "Run `antivenin check` for structure and source, then `antivenin verify` for "
        "proofs and examples. Keep input validation at the native application boundary "
        "and use ordinary pytest tests for framework behavior."
    ),
}
TOOLS = {
    "verifiedmark_verify": (
        "Verify a Python spec or directory in the current workspace.",
        {"path": TEXT, "no_cache": BOOL},
        ["path"],
    ),
    "verifiedmark_prove_fn": (
        "Prove selected exports and dependency obligations without running examples.",
        {
            "path": TEXT,
            "function": TEXT,
            "functions": {"type": "array", "minItems": 1, "items": TEXT},
            "no_cache": BOOL,
        },
        ["path"],
    ),
    "verifiedmark_parse": ("Parse a Python profile spec.", {"path": TEXT, "markdown": TEXT}, []),
    "verifiedmark_guide": (
        "Read the authoring guide for the active profile.",
        {"topic": {"enum": ["all", *GUIDE]}},
        [],
    ),
}


class RpcError(ValueError):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def tool_list() -> list[dict]:
    return [
        {
            "name": name,
            "description": description,
            "inputSchema": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
                **(
                    {"oneOf": [{"required": ["path"]}, {"required": ["markdown"]}]}
                    if name == "verifiedmark_parse"
                    else {}
                ),
            },
        }
        for name, (description, properties, required) in TOOLS.items()
    ]


class Oracle:
    def __init__(self, root: Path, z3: SolverInput):
        self.root = root
        self.z3 = replace(z3, cache=None, cache_scope="") if isinstance(z3, Solver) else z3

    def dispatch(self, method: str, params: dict) -> dict:
        match method:
            case "initialize":
                requested = params.get("protocolVersion")
                return {
                    "protocolVersion": requested
                    if isinstance(requested, str) and requested in HANDSHAKES
                    else PROTOCOL,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "antivenin", "version": __version__},
                }
            case "ping":
                return {}
            case "tools/list":
                return {"tools": tool_list()}
            case "tools/call":
                try:
                    result = self.call_tool(params.get("name"), params.get("arguments", {}))
                except OSError as error:
                    raise RpcError(-32000, str(error)) from error
                return {
                    "content": [{"type": "text", "text": json.dumps(result, sort_keys=True)}],
                    "structuredContent": result,
                }
            case _:
                raise RpcError(-32601, f"Unknown method: {method}")

    def call_tool(self, name: object, arguments: object) -> dict:
        if not isinstance(name, str) or name not in TOOLS or not isinstance(arguments, dict):
            raise RpcError(-32602, "Expected a known tool and an arguments object.")
        _, allowed, required = TOOLS[name]
        if arguments.keys() - allowed.keys() or any(key not in arguments for key in required):
            raise RpcError(-32602, "Unexpected or missing tool arguments.")
        if "no_cache" in arguments and type(arguments["no_cache"]) is not bool:
            raise RpcError(-32602, "no_cache must be Boolean.")
        match name:
            case "verifiedmark_guide":
                return _guide(arguments.get("topic", "all"))
            case "verifiedmark_parse":
                return self.parse(arguments)
            case "verifiedmark_prove_fn":
                selected = _function_names(arguments)
                path = self.spec_path(arguments["path"])
                return run([path], proof=True, z3=self.z3, functions=selected)
            case _:
                path = self.spec_path(arguments["path"], directory=True)
                specs, _ = discover([path])
                for spec in specs:
                    self.spec_path(str(spec))
                return run([path], proof=True, z3=self.z3)

    def spec_path(self, value: object, *, directory: bool = False) -> Path:
        if not isinstance(value, str) or not value:
            raise RpcError(-32602, "path must be a nonempty string.")
        candidate = Path(os.path.abspath(self.root / value))
        if not candidate.is_relative_to(self.root):
            raise RpcError(-32602, "Expected a specification path inside the workspace.")
        if candidate.suffix == ".py":
            candidate = candidate.with_suffix(SUFFIX)
        try:
            resolved = candidate.resolve()
        except (OSError, RuntimeError, ValueError) as error:
            raise RpcError(-32602, "Invalid workspace path.") from error
        if not resolved.is_relative_to(self.root) or not (
            resolved.name.endswith(SUFFIX) or directory and resolved.is_dir()
        ):
            raise RpcError(-32602, "Expected a specification path inside the workspace.")
        return resolved

    def parse(self, arguments: dict) -> dict:
        if set(arguments) == {"path"}:
            path = self.spec_path(arguments["path"])
            parsed, diagnostics, _ = parse_spec_file(path)
            return _ast(parsed.document if parsed else None, diagnostics)
        markdown = arguments.get("markdown")
        if set(arguments) != {"markdown"} or not isinstance(markdown, str) or not markdown:
            raise RpcError(-32602, "Supply either path or nonempty markdown.")
        try:
            adapted, adapter = adapt(markdown)
            parsed = parse_document(adapted, spec_path="<inline>")
            if parsed.spec is None:
                return _ast(None, parsed.diagnostics)
            validate_executable_syntax(parsed.spec, adapter)
            if parsed.spec.document_kind != "manifest":
                functions_in(parsed.spec, adapter)
        except VerificationError as error:
            return _ast(None, [error.diagnostic(Path("<inline>"))])
        return _ast(parsed.spec, [])


def _guide(topic: object) -> dict:
    if not isinstance(topic, str) or topic not in {"all", *GUIDE}:
        raise RpcError(-32602, "Unknown guide topic.")
    markdown = "\n\n".join(GUIDE.values()) if topic == "all" else GUIDE[topic]
    return {"profile": PROFILE, "topic": topic, "markdown": markdown}


def _function_names(arguments: dict) -> tuple[str, ...]:
    if "function" in arguments and "functions" in arguments:
        raise RpcError(-32602, "Use either function or functions.")
    if "function" in arguments:
        values = [arguments["function"]]
    elif "functions" in arguments:
        values = arguments["functions"]
        if not isinstance(values, list) or not values:
            raise RpcError(-32602, "functions must be a nonempty array.")
    else:
        return ()
    if any(not isinstance(value, str) or not value for value in values):
        raise RpcError(-32602, "Function names must be nonempty strings.")
    return tuple(dict.fromkeys(values))


def _ast(document, diagnostics: list[Diagnostic]) -> dict:
    payload = {
        "schema_version": AST_SCHEMA_VERSION,
        "profile": PROFILE,
        "passed": document is not None,
        "diagnostics": [diagnostic.to_dict() for diagnostic in diagnostics],
    }
    if document is not None:
        payload["spec"] = document.to_dict()
    return payload


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def respond(oracle: Oracle, line: str) -> dict | None:
    try:
        request = json.loads(line)
    except ValueError:
        return _error(None, -32700, "Invalid JSON.")
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid request.")
    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params", {})
    if not isinstance(method, str) or not isinstance(params, dict):
        return _error(request_id, -32602, "Expected a method and object params.")
    if "id" not in request:
        return None
    try:
        result = oracle.dispatch(method, params)
    except RpcError as error:
        return _error(request_id, error.code, str(error))
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(stdin: TextIO, stdout: TextIO, *, z3: SolverInput) -> None:
    root = workspace_root(Path.cwd() / "_oracle.py.v.md").resolve()
    oracle = Oracle(root, z3)
    for line in stdin:
        response = respond(oracle, line)
        if response is not None:
            print(json.dumps(response, sort_keys=True), file=stdout, flush=True)
