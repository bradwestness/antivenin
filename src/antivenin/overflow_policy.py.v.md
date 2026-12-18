# antivenin/overflow_policy

Antivenin compares parsed arithmetic modes when applying directory ceilings,
checking imports, refining interfaces, and binding implementations. Both
inputs come from the Core parser or the default mode.

## Permissions

- Only: `pure`

## Behavior

### `narrower_overflow(parent: str, child: str) -> bool`

- Given `parent == "unbounded" or parent == "checked" or parent == "bv"`
- Given `child == "unbounded" or child == "checked" or child == "bv"`
- When `parent == "unbounded"`, returns `result == true`
- When `parent == "checked"`, returns `result == (child == "checked")`
- When `parent == "bv"`, returns `result == (child == "bv")`

| parent | child | returns |
| --- | --- | --- |
| "unbounded" | "unbounded" | true |
| "unbounded" | "checked" | true |
| "unbounded" | "bv" | true |
| "checked" | "unbounded" | false |
| "checked" | "checked" | true |
| "checked" | "bv" | false |
| "bv" | "unbounded" | false |
| "bv" | "checked" | false |
| "bv" | "bv" | true |
