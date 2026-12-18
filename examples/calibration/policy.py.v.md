# calibration/policy

Convert each raw reading to the calibrated scale and classify it against an
inclusive operating band. A missing reading has its own classification.

## Permissions

- Only: `pure`

## Behavior

### `normalize(raw: float, *, offset: float = 0.0) -> float`

- Given `-1000.0 <= raw <= 1000.0`
- Given `-10.0 <= offset <= 10.0`
- Returns `result == raw / 2.0 + offset`
- Returns `-510.0 <= result <= 510.0`

| raw | offset | returns |
| --- | --- | --- |
| 0.25 | | 0.125 |
| 0.25 | -0.5 | -0.375 |
| -1000.0 | -10.0 | -510.0 |
| 1000.0 | 10.0 | 510.0 |

### `classify(value: float | None, lower: float, upper: float) -> str`

- Given `-510.0 <= lower <= upper <= 510.0`
- Given `value is None or -510.0 <= unwrap(value) <= 510.0`
- When `value is None`, returns `result == "missing"`
- When `value is not None and unwrap(value) < lower`, returns `result == "low"`
- When `value is not None and unwrap(value) > upper`, returns `result == "high"`
- When `value is not None and lower <= unwrap(value) <= upper`, returns `result == "ok"`

| value | lower | upper | returns |
| --- | --- | --- | --- |
| None | 0.0 | 1.0 | "missing" |
| -0.125 | 0.0 | 1.0 | "low" |
| -0.0 | 0.0 | 1.0 | "ok" |
| 1.0 | 0.0 | 1.0 | "ok" |
| 1.125 | 0.0 | 1.0 | "high" |
