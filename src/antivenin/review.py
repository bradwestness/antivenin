"""Find and configure the Python implementations collapsed in GitHub diffs."""

import os
import re
import subprocess
from pathlib import Path

from .discovery import local_review_pair
from .editor_settings import with_file_nesting
from .verification import parse_spec_file

ATTRIBUTE = "linguist-generated"
START = "# BEGIN Antivenin verified implementations"
END = "# END Antivenin verified implementations"


def git_root() -> Path:
    return Path(os.fsdecode(_git(Path.cwd(), ["rev-parse", "--show-toplevel"]).removesuffix(b"\n")))


def _git(root: Path, args: list[str], *, stdin: bytes | None = None) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(root), *args], input=stdin, capture_output=True, check=False
    )
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def collapsed_specs(root: Path) -> list[Path]:
    files = _git(
        root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", "*.py"]
    )
    attributes = _git(root, ["check-attr", "-z", "--stdin", ATTRIBUTE], stdin=files)
    fields = attributes.split(b"\0")
    return sorted(
        {
            (root / os.fsdecode(name)).with_suffix(".py.v.md")
            for name, value in zip(fields[0:-1:3], fields[2:-1:3], strict=True)
            if value in {b"set", b"true"}
        }
    )


def initialize(root: Path, *, vscode: bool, collapse: list[Path]) -> None:
    updates = []
    if vscode:
        settings = root / ".vscode" / "settings.json"
        before = _contents(settings, "{}\n")
        updates.append((settings, before, with_file_nesting(before)))
    if collapse:
        attributes = root / ".gitattributes"
        before = _contents(attributes, "")
        entries = [_collapse_entry(root, path) for path in collapse]
        updates.append((attributes, before, _with_entries(before, entries)))
    for path, before, after in updates:
        if before != after:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(after.encode("utf-8"))


def _contents(path: Path, default: str) -> str:
    if path.resolve() != path:
        raise ValueError(f"Configuration must use its own repository path: {path}")
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return default


def _collapse_entry(root: Path, requested: Path) -> str:
    source = Path(os.path.abspath(requested))
    if source.suffix != ".py" or not source.is_relative_to(root) or not source.is_file():
        raise ValueError(f"Expected a Python implementation within {root}: {requested}")
    spec = source.with_suffix(".py.v.md")
    if not local_review_pair(spec):
        raise ValueError(f"{requested} needs a regular, local paired behavior specification.")
    paired, diagnostics, _ = parse_spec_file(spec)
    if paired is None or paired.document.document_kind != "behavior":
        detail = f" {diagnostics[0].message}" if diagnostics else ""
        raise ValueError(f"{requested} needs a paired behavior specification.{detail}")

    pattern = "/" + source.relative_to(root).as_posix()
    escaped = re.sub(r"([\\*?\[\]])", r"\\\1", pattern)
    return f"{_git_quote(escaped)} {ATTRIBUTE}=true"


def _git_quote(path: str) -> str:
    value = []
    for byte in os.fsencode(path):
        if byte in (34, 92):
            value.append("\\" + chr(byte))
        elif 32 <= byte <= 126:
            value.append(chr(byte))
        else:
            value.append(f"\\{byte:03o}")
    return '"' + "".join(value) + '"'


def _with_entries(text: str, entries: list[str]) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    if START not in text and END not in text:
        prefix = text.rstrip("\r\n") + newline * 2 if text else ""
        return prefix + newline.join([START, *sorted(set(entries)), END]) + newline

    lines = text.splitlines()
    if lines.count(START) != 1 or lines.count(END) != 1 or lines.index(START) > lines.index(END):
        raise ValueError("Invalid Antivenin block in .gitattributes.")
    start, end = lines.index(START), lines.index(END)
    updated = [*lines[: start + 1], *sorted(set(lines[start + 1 : end] + entries)), *lines[end:]]
    return newline.join(updated) + newline
