import json
import shutil
import subprocess
from pathlib import Path

import pytest

from antivenin.cli import main
from antivenin.editor_settings import with_file_nesting
from antivenin.review import collapsed_specs

SPEC = """# Value

## Permissions

- Only: `pure`

## Behavior

### `value(number: int) -> int`

- Returns `result == number`
"""


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _pair(source: Path) -> Path:
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("def value(number: int) -> int:\n    return number\n", encoding="utf-8")
    spec = source.with_suffix(".py.v.md")
    spec.write_text(SPEC, encoding="utf-8")
    return spec


def test_editor_setup_preserves_jsonc_comments_and_other_patterns():
    original = """{
      // Workspace preferences
      "editor.tabSize": 4,
      "explorer.fileNesting.enabled": false,
      "explorer.fileNesting.patterns": {
        "*.py.v.md": "${capture}.pyi",
        "*.ts": "${capture}.js", // Generated output
      },
    }
    """
    updated = with_file_nesting(original)
    assert "// Workspace preferences" in updated
    assert "// Generated output" in updated
    assert '"editor.tabSize": 4' in updated
    assert '"explorer.fileNesting.enabled": true' in updated
    assert '"*.ts": "${capture}.js"' in updated
    assert '"*.py.v.md": "${capture}.pyi, ${capture}.py"' in updated
    assert with_file_nesting(updated) == updated


def test_init_collapses_only_the_selected_literal_path(repository: Path):
    selected = repository / "rules" / "stock [v1].py"
    spec = _pair(selected)
    _pair(repository / "rules" / "stock v.py")
    attributes = repository / ".gitattributes"
    attributes.write_text("* text=auto\n", encoding="utf-8")

    args = ["init", "--vscode", "--collapse-verified", str(selected)]
    assert main(args) == 0
    before = attributes.read_text(encoding="utf-8")
    assert before.startswith("* text=auto\n")
    assert collapsed_specs(repository) == [spec]
    assert main(args) == 0
    assert attributes.read_text(encoding="utf-8") == before
    settings = json.loads((repository / ".vscode" / "settings.json").read_text(encoding="utf-8"))
    assert settings["explorer.fileNesting.patterns"]["*.py.v.md"] == "${capture}.py"


def test_pair_check_rejects_a_deleted_spec_even_if_another_proves(
    repository: Path, capsys: pytest.CaptureFixture[str]
):
    source = repository / "hidden.py"
    spec = _pair(source)
    surviving = _pair(repository / "visible.py")
    assert main(["init", "--collapse-verified", str(source)]) == 0
    spec.unlink()

    assert main(["verify", "--check-pairs", "--json", str(surviving)]) == 1
    report = json.loads(capsys.readouterr().out)
    [diagnostic] = report["diagnostics"]
    assert diagnostic["stage"] == "export"
    assert diagnostic["spec"] == str(spec)
    assert diagnostic["file"] == str(source)


@pytest.mark.skipif(shutil.which("z3") is None, reason="Z3 is required for contract proof")
def test_pair_check_proves_the_collapsed_module_outside_requested_paths(
    repository: Path, capsys: pytest.CaptureFixture[str]
):
    source = repository / "hidden.py"
    _pair(source)
    surviving = _pair(repository / "visible.py")
    assert main(["init", "--collapse-verified", str(source)]) == 0
    source.write_text("def value(number: int) -> int:\n    return number + 1\n", encoding="utf-8")

    assert main(["verify", "--check-pairs", "--json", str(surviving)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["stage"] == "proof"
    assert report["summary"]["specs_checked"] == 2


def test_init_handles_bom_and_preserves_crlf(repository: Path):
    settings = repository / ".vscode" / "settings.json"
    settings.parent.mkdir()
    settings.write_bytes(b'\xef\xbb\xbf{\r\n  "editor.tabSize": 4\r\n}\r\n')

    assert main(["init", "--vscode"]) == 0
    updated = settings.read_bytes()
    assert updated.startswith(b'\xef\xbb\xbf{\r\n  "editor.tabSize": 4,\r\n')
    assert b"\n" not in updated.replace(b"\r\n", b"")
    assert main(["init", "--vscode"]) == 0
    assert settings.read_bytes() == updated


def test_init_rejects_settings_symlink(repository: Path):
    outside = repository.parent / "unrelated-settings.json"
    outside.write_text("{}\n", encoding="utf-8")
    settings = repository / ".vscode" / "settings.json"
    settings.parent.mkdir()
    settings.symlink_to(outside)

    with pytest.raises(SystemExit) as error:
        main(["init", "--vscode"])
    assert error.value.code == 2
    assert outside.read_text(encoding="utf-8") == "{}\n"


def test_pair_check_rejects_a_symlink_spec(repository: Path, capsys: pytest.CaptureFixture[str]):
    source = repository / "hidden.py"
    spec = _pair(source)
    assert main(["init", "--collapse-verified", str(source)]) == 0
    outside = repository.parent / "unrelated.py.v.md"
    spec.rename(outside)
    spec.symlink_to(outside)

    assert main(["verify", "--check-pairs", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["stage"] == "export"
    assert report["diagnostics"][0]["spec"] == str(spec)


@pytest.mark.skipif(shutil.which("z3") is None, reason="Z3 is required for contract proof")
def test_pair_check_normalizes_explicit_parent_paths(
    repository: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    source = repository / "hidden.py"
    _pair(source)
    assert main(["init", "--collapse-verified", str(source)]) == 0
    nested = repository / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)

    assert main(["verify", "--check-pairs", "--json", "../hidden.py.v.md"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["specs_checked"] == 1
    assert report["summary"]["proofs_proved"] == 1
