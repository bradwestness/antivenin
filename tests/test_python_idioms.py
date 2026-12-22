import shutil
from pathlib import Path

import pytest

from antivenin.verification import run

ROOT = Path(__file__).resolve().parents[1]
Z3 = shutil.which("z3")

HEADER = """# Python idiom

## Permissions

- Only: `pure`

## Behavior

"""


def pair(root: Path, source: str, contracts: str) -> Path:
    spec = root / "value.py.v.md"
    spec.write_text(HEADER + contracts, encoding="utf-8")
    (root / "value.py").write_text(source, encoding="utf-8")
    return spec


@pytest.mark.skipif(Z3 is None, reason="Z3 is required for contract proof")
def test_literals_postponed_annotations_and_decoding_verify_together():
    report = run([ROOT / "conformance/python/idioms.py.v.md"], proof=True, z3=Z3)
    assert report["passed"], report["diagnostics"]
    assert report["summary"]["proofs_proved"] == 4


def test_module_initializers_cannot_execute_calls(tmp_path: Path):
    spec = pair(
        tmp_path,
        "LIMIT = len(b'x')\n\ndef value() -> int:\n    return LIMIT\n",
        "### `value() -> int`\n\n- Returns `result == 1`\n",
    )
    report = run([spec], proof=False)
    assert report["stage"] == "capabilities"
    assert "literal" in report["diagnostics"][0]["message"]


def test_a_local_assignment_does_not_read_the_global_constant(tmp_path: Path):
    spec = pair(
        tmp_path,
        "LIMIT = 10\n\ndef value() -> int:\n    LIMIT = LIMIT + 1\n    return LIMIT\n",
        "### `value() -> int`\n\n- Returns `result == 11`\n",
    )
    report = run([spec], proof=False)
    assert report["stage"] == "check"
    assert "Unbound local name" in report["diagnostics"][0]["message"]


@pytest.mark.skipif(Z3 is None, reason="Z3 is required for contract proof")
def test_from_bytes_proves_the_length_bound(tmp_path: Path):
    spec = pair(
        tmp_path,
        "def value(payload: bytes) -> int:\n    return int.from_bytes(payload, 'big')\n",
        "### `value(payload: bytes) -> int`\n\n- Returns `result >= 0`\n",
    )
    report = run([spec], proof=True, z3=Z3)
    assert report["stage"] == "proof"
    [diagnostic] = report["diagnostics"]
    assert "8-byte proof bound" in diagnostic["message"]
    assert len(diagnostic["witness"]["inputs"]["payload"]) > 8


@pytest.mark.skipif(Z3 is None, reason="Z3 is required for contract proof")
def test_bounded_indexed_bytes_have_their_unsigned_range(tmp_path: Path):
    spec = pair(
        tmp_path,
        "def value(frame: bytes) -> int:\n    return 256 * frame[0] + frame[1]\n",
        "### `value(frame: bytes) -> int`\n\n"
        "- Given `len(frame) == 2`\n- Returns `0 <= result <= 65535`\n\n"
        '| frame | returns |\n| --- | --- |\n| b"\\x01\\x02" | 258 |\n',
    )
    assert run([spec], proof=True, z3=Z3)["passed"]


@pytest.mark.skipif(Z3 is None, reason="Z3 is required for contract proof")
def test_postponed_record_annotations_run_in_the_checked_snapshot(tmp_path: Path):
    spec = pair(
        tmp_path,
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n\n"
        "@dataclass(frozen=True)\n"
        "class Reading:\n"
        "    sample: int\n\n"
        "def value(sample: int) -> Reading:\n"
        "    return Reading(sample)\n",
        "### `value(sample: int) -> Reading`\n\n"
        "- Returns `result.sample == sample`\n\n"
        "| sample | returns |\n| --- | --- |\n| 5 | Reading(5) |\n",
    )
    report = run([spec], proof=True, z3=Z3)
    assert report["passed"], report["diagnostics"]
    assert report["summary"]["examples_checked"] == 1


@pytest.mark.parametrize("private", ["__LIMIT", "__class__"])
def test_record_methods_reject_implicit_class_and_mangled_names(tmp_path: Path, private: str):
    spec = pair(
        tmp_path,
        "from dataclasses import dataclass\n\n"
        f"{private} = 10\n"
        "_Reading__LIMIT = 20\n\n"
        "@dataclass(frozen=True)\n"
        "class Reading:\n"
        f"    def number(self) -> int:\n        return {private}\n\n"
        "def value() -> int:\n    return Reading().number()\n",
        "### `value() -> int`\n\n- Returns `result == 10`\n",
    )
    report = run([spec], proof=False)
    assert report["stage"] == "capabilities"
    assert "name-mangled" in report["diagnostics"][0]["message"]
