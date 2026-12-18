# CSV calibration

Calibrate a batch of sensor readings with channel-specific offsets and operating
bands. The CLI accepts a CSV file or stdin and emits one JSON object per accepted
row. Runtime code uses the Python standard library.

```bash
python3 -m examples.calibration examples/calibration/readings.csv \
  --settings examples/calibration/settings.json
```

The sample produces two readings on the band edges, one low reading, one high
reading, and one missing reading. A blank `raw` cell becomes `null` in the output.
Malformed rows, unknown channels, and nonfinite or out-of-range readings are
reported by line number. Processing continues after those row errors and exits
with status 1. Invalid settings or a malformed CSV stream exit with status 2.

The contract proves binary64 conversion and inclusive threshold comparisons.
It also proves that normalization produces a value in the classifier's domain
and checks presence before inspecting an optional reading. The adapter checks
finite input ranges, band limits, and offsets before calling the policy.
[Policy contract](policy.py.v.md) · [Native tests](test_calibration.py)

```bash
uv run antivenin verify examples/calibration --json
uv run pytest examples/calibration -q
```
