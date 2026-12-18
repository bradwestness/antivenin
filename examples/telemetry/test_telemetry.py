import io
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from antivenin.solver import Solver
from antivenin.verification import run

from .frame import Reading, decode_frame
from .importer import ImportSummary, Issue, import_batch

EXAMPLE = Path(__file__).resolve().parent
FIXTURES = EXAMPLE / "fixtures"


class ShortReads(io.BytesIO):
    def read(self, size: int = -1) -> bytes:
        assert 0 <= size <= 255
        return super().read(min(size, 2))


def test_decoder_matches_struct_for_every_16_bit_field_value():
    for sequence in range(65536):
        value = sequence - 32768
        encoded = struct.pack(">2sBBHh", b"TM", 5, 7, sequence, value)
        assert decode_frame(encoded) == Reading(7, sequence, value)


def test_short_reads_preserve_frames_and_resume_after_invalid_data():
    source = ShortReads((FIXTURES / "batch.bin").read_bytes())
    readings = []
    issues = []
    positions = []

    def accept(reading: Reading) -> None:
        readings.append(reading)
        positions.append(source.tell())

    summary = import_batch(source, accept=accept, report_issue=issues.append)

    assert positions == [9, 36]
    assert readings == [Reading(7, 258, -100), Reading(9, 1, -32768)]
    assert issues == [
        Issue(9, "duplicate", "sensor 7 sequence 258"),
        Issue(18, "malformed", "invalid telemetry frame"),
        Issue(36, "malformed", "truncated record"),
    ]
    assert summary == ImportSummary(2, 1, 2)


def test_deduplication_uses_both_fields_and_preserves_the_first_reading():
    def record(sensor: int, sequence: int, value: int) -> bytes:
        frame = struct.pack(">2sBBHh", b"TM", 5, sensor, sequence, value)
        return bytes([len(frame)]) + frame

    readings = []
    issues = []
    source = io.BytesIO(record(1, 7, 90) + record(2, 7, 91) + record(1, 8, 92) + record(1, 7, 99))

    assert import_batch(
        source, accept=readings.append, report_issue=issues.append
    ) == ImportSummary(3, 1, 0)
    assert readings == [Reading(1, 7, 90), Reading(2, 7, 91), Reading(1, 8, 92)]
    assert issues == [Issue(27, "duplicate", "sensor 1 sequence 7")]


def test_empty_stream_and_empty_frame_have_different_outcomes():
    readings = []
    issues = []
    assert import_batch(
        io.BytesIO(), accept=readings.append, report_issue=issues.append
    ) == ImportSummary(0, 0, 0)
    frame = (FIXTURES / "negative.bin").read_bytes()
    source = io.BytesIO(b"\x00" + bytes([len(frame)]) + frame)
    assert import_batch(
        source, accept=readings.append, report_issue=issues.append
    ) == ImportSummary(1, 0, 1)
    assert readings == [Reading(7, 258, -100)]
    assert issues == [Issue(0, "malformed", "invalid telemetry frame")]


@pytest.mark.parametrize("stdin", [False, True], ids=["file", "stdin"])
def test_cli_emits_accepted_readings_and_reports_bad_records(stdin: bool):
    batch = FIXTURES / "batch.bin"
    result = subprocess.run(
        [sys.executable, "-m", "examples.telemetry", "-" if stdin else str(batch)],
        cwd=EXAMPLE.parents[1],
        input=batch.read_bytes() if stdin else None,
        capture_output=True,
        timeout=5,
    )
    assert result.returncode == 1
    assert [json.loads(line) for line in result.stdout.splitlines()] == [
        {"sensor_id": 7, "sequence": 258, "milliunits": -100},
        {"sensor_id": 9, "sequence": 1, "milliunits": -32768},
    ]
    *issues, summary = [json.loads(line) for line in result.stderr.splitlines()]
    assert [(issue["offset"], issue["kind"]) for issue in issues] == [
        (9, "duplicate"),
        (18, "malformed"),
        (36, "malformed"),
    ]
    assert summary == {"accepted": 2, "duplicates": 1, "malformed": 2}


def test_cli_reports_a_closed_output_pipe_once():
    frame = (FIXTURES / "negative.bin").read_bytes()
    reader, writer = os.pipe()
    os.close(reader)
    with os.fdopen(writer, "wb") as output:
        result = subprocess.run(
            [sys.executable, "-m", "examples.telemetry", "-"],
            cwd=EXAMPLE.parents[1],
            input=bytes([len(frame)]) + frame,
            stdout=output,
            stderr=subprocess.PIPE,
            timeout=5,
        )
    assert result.returncode == 2
    assert len(result.stderr.splitlines()) == 1
    assert result.stderr.startswith(b"telemetry: ")


def test_proof_refutes_the_off_by_one_length_check(tmp_path: Path):
    z3 = shutil.which("z3")
    if z3 is None:
        pytest.skip("Z3 is required for the proof example")
    spec = tmp_path / "frame.py.v.md"
    shutil.copyfile(EXAMPLE / spec.name, spec)
    shutil.copytree(FIXTURES, tmp_path / "fixtures")
    original = (EXAMPLE / "frame.py").read_text(encoding="utf-8")
    broken = original.replace("len(frame) != 8", "len(frame) != 7")
    assert broken != original
    (tmp_path / "frame.py").write_text(broken, encoding="utf-8")

    report = run([spec], proof=True, z3=Solver(z3, timeout_ms=15000))
    assert report["stage"] == "proof"
    [diagnostic] = report["diagnostics"]
    assert diagnostic["target"] == "decode_frame"
    assert diagnostic["message"] == "Index can be out of bounds."
    witness = bytes(diagnostic["witness"]["inputs"]["frame"])
    assert len(witness) == 7
    assert witness.startswith(b"TM\x05")
