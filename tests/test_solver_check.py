import shutil
from pathlib import Path

import pytest

from antivenin.cli import main


def test_doctor_reports_a_missing_solver(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setenv("ANTIVENIN_Z3", "antivenin-nonexistent-executable")
    assert main(["doctor"]) == 1
    assert "antivenin-nonexistent-executable" in capsys.readouterr().err


def test_doctor_reports_the_selected_executable_and_version(capsys: pytest.CaptureFixture[str]):
    executable = shutil.which("z3")
    if executable is None:
        pytest.skip("Z3 is required to probe its version")
    assert main(["doctor", "--z3", executable]) == 0
    output = capsys.readouterr().out
    assert str(Path(executable).absolute()) in output
    assert "Z3 version " in output
