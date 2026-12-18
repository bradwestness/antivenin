import io
import json

from .__main__ import main


def test_calibration_uses_channel_settings_and_keeps_missing_readings(
    tmp_path, monkeypatch, capsys
):
    settings = tmp_path / "settings.json"
    settings.write_text(
        '{"a": {"offset": 0.25, "lower": 1, "upper": 2},'
        ' "b": {"offset": -0.5, "lower": 0, "upper": 1}}'
    )
    monkeypatch.setattr("sys.stdin", io.StringIO("channel,raw\na,1.5\nb,1\nb,\na,3.5\n"))

    assert main(["-", "--settings", str(settings)]) == 0
    assert [json.loads(line) for line in capsys.readouterr().out.splitlines()] == [
        {"channel": "a", "value": 1.0, "status": "ok"},
        {"channel": "b", "value": 0.0, "status": "ok"},
        {"channel": "b", "value": None, "status": "missing"},
        {"channel": "a", "value": 2.0, "status": "ok"},
    ]


def test_bad_readings_are_reported_and_later_rows_still_run(tmp_path, capsys):
    settings = tmp_path / "settings.json"
    settings.write_text('{"a": {"offset": 0, "lower": 0, "upper": 1}}')
    batch = tmp_path / "readings.csv"
    batch.write_text("channel,raw\na,nan\na,inf\na,1001\nb,1\na,4\n")

    assert main([str(batch), "--settings", str(settings)]) == 1
    output = capsys.readouterr()
    assert json.loads(output.out) == {"channel": "a", "value": 2.0, "status": "high"}
    assert all(f"line {line}:" in output.err for line in range(2, 6))


def test_invalid_settings_reject_the_batch_before_output(tmp_path, capsys):
    settings = tmp_path / "settings.json"
    settings.write_text('{"a": {"offset": true, "lower": 0, "upper": 1}}')

    assert main(["-", "--settings", str(settings)]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "settings must be numbers" in output.err
