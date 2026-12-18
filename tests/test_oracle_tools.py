import io
import json
import shutil
from pathlib import Path

import pytest
from verifiedmark import validate_report

from antivenin.editor_server import Editor, read_message, serve_editor, write_message
from antivenin.oracle import serve
from antivenin.solver import Solver

Z3 = shutil.which("z3")
SPEC = """# Answers

## Permissions

- Only: `pure`

## Behavior

### `good() -> bool`

- Returns `result == true`

### `bad() -> bool`

- Returns `result == true`
"""


@pytest.fixture
def pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    spec = tmp_path / "answers.py.v.md"
    spec.write_text(SPEC, encoding="utf-8")
    spec.with_suffix("").with_suffix("").write_text(
        "def good() -> bool:\n    return True\n\ndef bad() -> bool:\n    return False\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    return spec


def request(method: str, *, request_id: int | None = None, **params) -> dict:
    result = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id is not None:
        result["id"] = request_id
    return result


@pytest.mark.skipif(Z3 is None, reason="Z3 is required to test the verification server")
def test_mcp_proofs_are_targeted_and_have_no_full_verification_receipt(pair: Path):
    queries = [
        request("initialize", request_id=1, protocolVersion="2025-11-25"),
        request("notifications/initialized"),
        request("tools/list", request_id=2),
        request(
            "tools/call",
            request_id=3,
            name="verifiedmark_prove_fn",
            arguments={"path": pair.name, "function": "good"},
        ),
        request(
            "tools/call", request_id=4, name="verifiedmark_verify", arguments={"path": pair.name}
        ),
        request(
            "tools/call", request_id=5, name="verifiedmark_parse", arguments={"markdown": SPEC}
        ),
        request("tools/call", request_id=6, name="verifiedmark_verify", arguments={"path": "../"}),
    ]
    stdin = io.StringIO("".join(json.dumps(item) + "\n" for item in queries))
    stdout = io.StringIO()
    cache = pair.parent / "cache"
    serve(stdin, stdout, z3=Solver(Z3).with_cache(cache))
    assert not list(cache.glob("*.unsat"))
    results = {
        message["id"]: message for message in map(json.loads, stdout.getvalue().splitlines())
    }

    assert results[1]["result"]["protocolVersion"] == "2025-11-25"
    assert len(results[2]["result"]["tools"]) == 4
    proof = results[3]["result"]["structuredContent"]
    assert proof["passed"] and proof["summary"]["proofs_proved"] == 1
    assert proof["extensions"]["mode"] == "prove"
    assert "digests" not in proof
    assert validate_report(proof) == []
    full = results[4]["result"]["structuredContent"]
    assert not full["passed"] and full["diagnostics"][0]["target"] == "bad"
    assert validate_report(full) == []
    assert results[5]["result"]["structuredContent"]["passed"]
    assert results[6]["error"]["code"] == -32602


@pytest.mark.skipif(Z3 is None, reason="Z3 is required to test the editor server")
def test_lsp_publishes_counterexamples_and_contract_previews(pair: Path):
    source_uri = pair.with_suffix("").with_suffix("").as_uri()
    queries = [
        request("initialize", request_id=1),
        request("textDocument/didOpen", textDocument={"uri": source_uri, "text": ""}),
        request(
            "textDocument/hover",
            request_id=2,
            textDocument={"uri": pair.as_uri()},
            position={"line": 14, "character": 4},
        ),
        request("shutdown", request_id=3),
        request("exit"),
    ]
    incoming, outgoing = io.BytesIO(), io.BytesIO()
    for item in queries:
        write_message(incoming, item)
    incoming.seek(0)
    assert serve_editor(incoming, outgoing, z3=Z3) == 0
    outgoing.seek(0)
    messages = []
    while (message := read_message(outgoing)) is not None:
        messages.append(message)
    diagnostics = [
        item
        for message in messages
        if message.get("method") == "textDocument/publishDiagnostics"
        for item in message["params"]["diagnostics"]
    ]
    [diagnostic] = diagnostics
    assert "Counterexample:" in diagnostic["message"]
    assert diagnostic["range"]["start"]["line"] > 0
    hover = next(message["result"] for message in messages if message.get("id") == 2)
    assert "Returns `result == true`" in hover["contents"]["value"]


def test_editor_ignores_derived_specification_outside_workspace(tmp_path: Path):
    root = tmp_path / "workspace"
    root.mkdir()
    source = root / "answers.py"
    outside = tmp_path / "outside.py.v.md"
    outside.write_text(SPEC, encoding="utf-8")
    source.write_text("def good() -> bool:\n    return True\n", encoding="utf-8")
    source.with_suffix(".py.v.md").symlink_to(outside)

    output = io.BytesIO()
    editor = Editor(root, output, "z3")
    assert editor.hover(source, 0) is None
    editor.publish(source)
    assert not output.getvalue()


def test_editor_refreshes_importers_that_reported_against_a_saved_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    origin = tmp_path / "parent.py.v.md"
    child = tmp_path / "child.py.v.md"
    for path in (origin, child):
        path.write_text(SPEC, encoding="utf-8")
    broken = True

    def verify(paths, **kwargs):
        issue = {"stage": "proof", "severity": "error", "message": "Failed", "file": str(child)}
        return {"diagnostics": [issue] if broken and paths == [origin] else []}

    monkeypatch.setattr("antivenin.editor_server.run", verify)
    output = io.BytesIO()
    editor = Editor(tmp_path, output, "z3")
    editor.publish(origin)
    assert editor.diagnostics[origin][child]

    broken = False
    editor.publish(child)
    assert editor.diagnostics[origin] == {}
    assert editor.diagnostics[child] == {}
