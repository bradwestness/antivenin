import io
import json
import subprocess
import sys
from pathlib import Path

from .__main__ import main


def test_daily_totals_are_separate_and_stop_at_each_riders_cap(tmp_path, capsys):
    batch = tmp_path / "trips.csv"
    batch.write_text("rider,zones\nmika,1\nalex,2\nmika,2\nalex,1\nmika,3\nmika,1\n")

    assert main([str(batch)]) == 0
    assert [json.loads(line) for line in capsys.readouterr().out.splitlines()] == [
        {"rider": "alex", "total_cents": 625},
        {"rider": "mika", "total_cents": 650},
    ]


def test_custom_cap_applies_even_if_first_fare_exceeds_it(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("rider,zones\nlee,3\nlee,1\n"))

    assert main(["-", "--cap", "200"]) == 0
    assert json.loads(capsys.readouterr().out) == {"rider": "lee", "total_cents": 200}


def test_invalid_zone_aborts_the_statement(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("rider,zones\nlee,1\nlee,4\n"))

    assert main(["-"]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "line 3: zone count must be 1, 2, or 3" in output.err


def test_closed_stdout_exits_without_a_traceback(tmp_path):
    batch = tmp_path / "trips.csv"
    batch.write_text("rider,zones\n" + "".join(f"rider-{index},1\n" for index in range(30000)))
    project = Path(__file__).resolve().parents[2]

    with subprocess.Popen(
        [sys.executable, "-m", "examples.transit_fares", str(batch)],
        cwd=project,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as command:
        assert json.loads(command.stdout.readline())["total_cents"] == 250
        command.stdout.close()
        assert command.wait(timeout=10) == 2
        assert command.stderr.read() == ""
