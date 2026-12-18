"""Enforce the repository's Python source file size limit."""

from pathlib import Path

MAX_LINES = 500
ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    paths = sorted(
        path
        for directory in ("src", "examples")
        for path in (ROOT / directory).rglob("*.py")
        if not any(part.startswith(".") for part in path.relative_to(ROOT).parts)
    )
    oversized = []
    for path in paths:
        with path.open(encoding="utf-8") as source:
            count = sum(1 for _ in source)
        if count > MAX_LINES:
            oversized.append((path, count))
    for path, count in oversized:
        print(f"{path.relative_to(ROOT)}: {count} lines, limit {MAX_LINES}")
    if not paths:
        print("No Python source files found.")
    elif not oversized:
        print(f"Checked {len(paths)} Python source files ({MAX_LINES}-line limit).")
    return int(not paths or bool(oversized))


if __name__ == "__main__":
    raise SystemExit(main())
